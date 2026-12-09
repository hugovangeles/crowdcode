"""``fetch_url`` for the session build agent: read a public web page, safely.

Only http(s) on public addresses: every hop of a redirect is re-checked, so a page cannot bounce the backend into
localhost, the cloud metadata address or the company LAN (SSRF). Downloads are capped and the result is truncated.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from html import unescape
from urllib.parse import urljoin, urlsplit

from app.core.http import http_client

MAX_BYTES = 3_000_000
MAX_CHARS = {"text": 40_000, "html": 80_000}
_UA = "CrowdCode-agent/1.0 (+fetch_url)"


class WebFetchError(Exception):
    pass


def _check_public(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise WebFetchError("only http(s) URLs with a host name are allowed")
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise WebFetchError(f"cannot resolve {parts.hostname}: {exc}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%", 1)[0])
        if not ip.is_global:
            raise WebFetchError(f"{parts.hostname} resolves to a non-public address; only public web pages can be fetched")


def html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript|svg|template)\b.*?</\1>", " ", html)
    html = re.sub(r"(?is)<!--.*?-->", " ", html)
    html = re.sub(r"(?is)<a\b[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", r"\2 [\1]", html)
    html = re.sub(r"(?is)<h([1-6])\b[^>]*>", lambda m: "\n" + "#" * int(m.group(1)) + " ", html)
    html = re.sub(r"(?is)<img\b[^>]*alt=[\"']([^\"']*)[\"'][^>]*>", r" [image: \1] ", html)
    html = re.sub(r"(?is)<(br|/p|/div|/li|/h[1-6]|/tr|/section|/header|/footer|/nav)\b[^>]*>", "\n", html)
    html = re.sub(r"(?is)<li\b[^>]*>", "\n- ", html)
    text = unescape(re.sub(r"(?s)<[^>]+>", " ", html))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def fetch_page(url: str, mode: str = "text") -> str:
    url = url.strip()
    if not urlsplit(url).scheme:
        url = "https://" + url
    mode = mode if mode in MAX_CHARS else "text"
    with http_client(timeout=20.0, follow_redirects=False, headers={"User-Agent": _UA, "Accept": "text/html,*/*;q=0.5"}) as client:
        for _hop in range(6):
            _check_public(url)
            with client.stream("GET", url) as resp:
                if resp.is_redirect and resp.headers.get("location"):
                    url = urljoin(url, resp.headers["location"])
                    continue
                if resp.status_code >= 400:
                    raise WebFetchError(f"HTTP {resp.status_code} from {url}")
                ctype = resp.headers.get("content-type", "")
                if ctype and not re.search(r"text/|html|xml|json", ctype):
                    raise WebFetchError(f"{url} is {ctype}, not a web page")
                body = b""
                for chunk in resp.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        break
                html = body[:MAX_BYTES].decode(resp.encoding or "utf-8", errors="replace")
                break
        else:
            raise WebFetchError("too many redirects")
    out = html if mode == "html" else html_to_text(html)
    limit = MAX_CHARS[mode]
    note = f"\n\n[truncated: {len(out) - limit} more characters]" if len(out) > limit else ""
    return f"URL: {url}\n\n{out[:limit]}{note}"
