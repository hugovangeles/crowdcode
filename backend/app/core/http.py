"""Outbound HTTP clients that trust the operating system's certificate store.

Company gateways often use an internal CA that IT installs into the OS store (macOS Keychain, Windows
cert store). httpx only trusts certifi by default, so without this a call that works from curl or
opencode fails here with CERTIFICATE_VERIFY_FAILED. ``truststore`` is optional: without it we fall back
to httpx defaults, which still honour SSL_CERT_FILE / SSL_CERT_DIR.
"""

from __future__ import annotations

import ssl
from functools import lru_cache
from typing import Any

import httpx


@lru_cache
def _verify() -> ssl.SSLContext | bool:
    try:
        import truststore

        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:  # noqa: BLE001 - not installed or unsupported platform: use httpx defaults
        return True


def http_client(**kwargs: Any) -> httpx.Client:
    kwargs.setdefault("verify", _verify())
    return httpx.Client(**kwargs)
