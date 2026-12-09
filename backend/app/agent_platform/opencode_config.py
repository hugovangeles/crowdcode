"""Read the opencode configuration hierarchy so CrowdCode follows the same providers, policies and agents.

Sources, lowest to highest precedence (matching opencode):

0. ``wellknown`` organisation defaults from ``<url>/.well-known/opencode`` for every URL the user logged in to
   with ``opencode auth login <url>`` (``type: wellknown`` entries in opencode's auth.json). This is where a
   company gateway's provider ``baseURL`` usually lives, so without it the provider list stays empty.
1. ``global``   ~/.config/opencode/opencode.json(c) and its ``agents/`` folder (the user's own config)
2. ``project``  opencode.json(c) and .opencode/opencode.json(c) + .opencode/agents/*.md in the project repo
3. ``system``   /Library/Application Support/opencode (macOS) or /etc/opencode: set by IT
4. ``managed``  macOS MDM preferences ``ai.opencode.managed``: set by IT, highest

Scalars from a higher source replace lower ones. **Policies are different**: every tier is evaluated on
its own (last matching rule in the tier wins) and a ``deny`` from any tier is final, so a project or a
user can only tighten what IT allows. CrowdCode's own project settings act as one more, innermost tier.

Secrets never leave this module: ``{env:...}`` and ``{file:...}`` are substituted only when a provider
client is built, never in what the API returns.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import plistlib
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.agent_platform.formats import parse_frontmatter, parse_jsonc
from app.core.config import DEFAULT_DATA_DIR, get_settings
from app.core.http import http_client
from app.core.logging import logger

TIER_ORDER = ["wellknown", "global", "project", "system", "managed"]  # low -> high precedence
CONFIG_NAMES = ["opencode.json", "opencode.jsonc"]

ProjectReader = tuple[Callable[[], list[str]], Callable[[str], str]]  # (list_files, read_file)


@dataclass
class ConfigSource:
    tier: str
    path: str
    data: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    # Reads {file:...} relative to this source; None when the source is a repo blob.
    base_dir: str = ""


@dataclass
class AgentFile:
    tier: str
    path: str
    agent_id: str
    meta: dict[str, Any]
    body: str


@dataclass
class LayeredConfig:
    sources: list[ConfigSource]
    agent_files: list[AgentFile]
    merged: dict[str, Any]
    policies: dict[str, list[dict[str, Any]]]  # tier -> rules
    instructions_present: list[str] = field(default_factory=list)
    # Tokens from wellknown logins (env name -> value). Like opencode, they are only used for {env:NAME}
    # substitution and never written to os.environ or returned by the API.
    env: dict[str, str] = field(default_factory=dict, repr=False)

    def public_view(self) -> dict[str, Any]:
        """What the UI may see: no substituted values, provider settings without apiKey/headers values."""
        return {
            "sources": [
                {"tier": s.tier, "path": s.path, "loaded": not s.error, "error": s.error, "keys": sorted(s.data.keys())}
                for s in self.sources
            ],
            "agent_files": [{"tier": a.tier, "path": a.path, "agent_id": a.agent_id} for a in self.agent_files],
            "default_model": self.merged.get("model", ""),
            "providers": [
                {
                    "id": pid,
                    "name": p.get("name", pid),
                    "package": p.get("package") or p.get("npm") or "",
                    "base_url": _redact_url((p.get("settings") or p.get("options") or {}).get("baseURL", "")),
                    "env": p.get("env") or [],
                    "models": sorted((p.get("models") or {}).keys()),
                }
                for pid, p in providers_block(self.merged).items()
            ],
            "policies": [{"tier": t, **r} for t in reversed(TIER_ORDER + ["crowdcode"]) for r in self.policies.get(t, [])],
            "instructions": self.instructions_present,
            "wellknown_tokens": sorted(self.env.keys()),
        }


def _redact_url(url: str) -> str:
    return re.sub(r"//[^/@]+@", "//***@", str(url))


def providers_block(cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """opencode v2 uses ``providers``; v1 used ``provider`` with ``npm`` + ``options``. Accept both."""
    out: dict[str, dict[str, Any]] = {}
    for key in ("provider", "providers"):
        block = cfg.get(key)
        if isinstance(block, dict):
            for pid, p in block.items():
                if isinstance(p, dict):
                    out[pid] = _deep_merge(out.get(pid, {}), p)
    return out


def _deep_merge(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    out = dict(a)
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _system_dir() -> Path:
    s = get_settings()
    if s.opencode_system_dir:
        return Path(s.opencode_system_dir)
    if sys.platform == "darwin":
        return Path("/Library/Application Support/opencode")
    if os.name == "nt":
        return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "opencode"
    return Path("/etc/opencode")


def _global_dir() -> Path:
    s = get_settings()
    if s.opencode_global_dir:
        return Path(s.opencode_global_dir)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return Path(xdg) / "opencode" if xdg else Path.home() / ".config" / "opencode"


def _managed_plists() -> list[Path]:
    s = get_settings()
    if s.opencode_managed_plist:
        return [Path(s.opencode_managed_plist)]
    if sys.platform != "darwin":
        return []
    user = os.environ.get("USER", "")
    paths = [Path(f"/Library/Managed Preferences/{user}/ai.opencode.managed.plist")] if user else []
    return [*paths, Path("/Library/Managed Preferences/ai.opencode.managed.plist")]


def _load_dir_sources(tier: str, base: Path) -> tuple[list[ConfigSource], list[AgentFile]]:
    sources: list[ConfigSource] = []
    agents: list[AgentFile] = []
    for name in CONFIG_NAMES:
        p = base / name
        if p.is_file():
            try:
                sources.append(ConfigSource(tier, str(p), parse_jsonc(p.read_text("utf-8")), base_dir=str(base)))
            except (OSError, ValueError) as exc:
                sources.append(ConfigSource(tier, str(p), {}, error=f"{type(exc).__name__}: {exc}"[:300]))
    for folder in ("agents", "agent"):
        d = base / folder
        if d.is_dir():
            for f in sorted(d.rglob("*.md")):
                try:
                    meta, body = parse_frontmatter(f.read_text("utf-8"))
                except OSError:
                    continue
                aid = str(meta.get("name") or f.relative_to(d).with_suffix("").as_posix())
                agents.append(AgentFile(tier, str(f), aid, meta, body))
    return sources, agents


def _load_project_sources(reader: ProjectReader | None) -> tuple[list[ConfigSource], list[AgentFile], list[str]]:
    if reader is None:
        return [], [], []
    list_files, read_file = reader
    try:
        files = list_files()
    except Exception as exc:  # noqa: BLE001 - a broken repo must not break analysis
        logger.warning("opencode project config unreadable", extra={"extra": {"error": str(exc)[:200]}})
        return [], [], []
    sources: list[ConfigSource] = []
    agents: list[AgentFile] = []
    # opencode: direct files first, then .opencode/ files (which win).
    for rel in [*CONFIG_NAMES, *(f".opencode/{n}" for n in CONFIG_NAMES)]:
        if rel in files:
            try:
                sources.append(ConfigSource("project", rel, parse_jsonc(read_file(rel))))
            except (OSError, ValueError) as exc:
                sources.append(ConfigSource("project", rel, {}, error=f"{type(exc).__name__}: {exc}"[:300]))
    for rel in sorted(files):
        m = re.match(r"^\.opencode/agents?/(.+)\.md$", rel)
        if m:
            try:
                meta, body = parse_frontmatter(read_file(rel))
            except (OSError, FileNotFoundError):
                continue
            agents.append(AgentFile("project", rel, str(meta.get("name") or m.group(1)), meta, body))
    instructions = [f for f in ("AGENTS.md", "CLAUDE.md") if f in files]
    return sources, agents, instructions


# ---------------------------------------------------------------------------
# Organisation config: <url>/.well-known/opencode
# ---------------------------------------------------------------------------

_WELLKNOWN_TTL = 600.0
_WELLKNOWN_MEM: dict[str, tuple[float, dict[str, Any]]] = {}


def _auth_file() -> Path:
    s = get_settings()
    if s.opencode_auth_file:
        return Path(os.path.expanduser(s.opencode_auth_file))
    xdg = os.environ.get("XDG_DATA_HOME")
    return (Path(xdg) if xdg else Path.home() / ".local" / "share") / "opencode" / "auth.json"


def wellknown_logins() -> tuple[list[str], dict[str, str]]:
    """URLs to load org config from, and the tokens saved by ``opencode auth login`` (env name -> token)."""
    s = get_settings()
    urls: list[str] = []
    tokens: dict[str, str] = {}
    if not s.opencode_wellknown_enabled:
        return urls, tokens
    try:
        auth = json.loads(_auth_file().read_text("utf-8"))
    except (OSError, ValueError):
        auth = {}
    for url, entry in (auth.items() if isinstance(auth, dict) else []):
        if isinstance(entry, dict) and entry.get("type") == "wellknown" and str(url).startswith(("https://", "http://")):
            urls.append(str(url).rstrip("/"))
            if entry.get("key") and isinstance(entry.get("token"), str):
                tokens[str(entry["key"])] = entry["token"]
    for url in (u.strip().rstrip("/") for u in s.opencode_wellknown_urls.split(",")):
        if url and url not in urls:
            urls.append(url)
    return urls, tokens


def _cache_path(url: str) -> Path:
    return DEFAULT_DATA_DIR / "cache" / "opencode-wellknown" / (hashlib.sha256(url.encode()).hexdigest()[:24] + ".json")


def _fetch_json(url: str, headers: dict[str, str] | None = None) -> Any:
    with http_client(timeout=get_settings().opencode_wellknown_timeout_seconds, follow_redirects=True) as client:
        resp = client.get(url, headers=headers or {})
    resp.raise_for_status()
    return resp.json()


def _wellknown_config(base_url: str, tokens: dict[str, str]) -> dict[str, Any]:
    """The org config for one URL: embedded ``config``, overridden by ``remote_config`` when present."""
    doc = _fetch_json(f"{base_url}/.well-known/opencode")
    if not isinstance(doc, dict):
        raise ValueError("well-known document is not a JSON object")
    cfg = doc.get("config") if isinstance(doc.get("config"), dict) else {}
    remote = doc.get("remote_config")
    if isinstance(remote, dict) and remote.get("url"):
        headers = {str(k): str(v) for k, v in substitute(remote.get("headers") or {}, env=tokens).items()}
        extra = _fetch_json(str(substitute(str(remote["url"]), env=tokens)), headers)
        if isinstance(extra, dict):
            cfg = {**cfg, **(extra.get("config") if isinstance(extra.get("config"), dict) else extra)}
    return cfg


def _load_wellknown_sources(urls: list[str], tokens: dict[str, str]) -> list[ConfigSource]:
    """Fetch each org config (cached for a few minutes); offline, fall back to the last copy on disk."""
    out: list[ConfigSource] = []
    for url in urls:
        path = f"{url}/.well-known/opencode"
        hit = _WELLKNOWN_MEM.get(url)
        if hit and time.monotonic() - hit[0] < _WELLKNOWN_TTL:
            out.append(ConfigSource("wellknown", path, hit[1]))
            continue
        cache = _cache_path(url)
        try:
            data = _wellknown_config(url, tokens)
        except Exception as exc:  # noqa: BLE001 - network / TLS / JSON: never break analysis
            err = f"{type(exc).__name__}: {exc}"[:300]
            try:
                data = json.loads(cache.read_text("utf-8"))
            except (OSError, ValueError):
                logger.warning("opencode well-known config unavailable", extra={"extra": {"url": url, "error": err}})
                out.append(ConfigSource("wellknown", path, {}, error=err))
                continue
            logger.warning("opencode well-known config offline: using cached copy", extra={"extra": {"url": url, "error": err}})
            out.append(ConfigSource("wellknown", path, data if isinstance(data, dict) else {}))
            continue
        _WELLKNOWN_MEM[url] = (time.monotonic(), data)
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(data), "utf-8")
        except OSError:
            pass
        out.append(ConfigSource("wellknown", path, data))
    return out


def load_layered_config(project_reader: ProjectReader | None = None) -> LayeredConfig:
    if not get_settings().opencode_compat_enabled:
        return LayeredConfig([], [], {}, {})
    wk_urls, wk_tokens = wellknown_logins()
    w_sources = _load_wellknown_sources(wk_urls, wk_tokens)
    g_sources, g_agents = _load_dir_sources("global", _global_dir())
    p_sources, p_agents, instructions = _load_project_sources(project_reader)
    s_sources, s_agents = _load_dir_sources("system", _system_dir())
    m_sources: list[ConfigSource] = []
    for plist in _managed_plists():
        if plist.is_file():
            try:
                with plist.open("rb") as fh:
                    data = plistlib.load(fh)
                m_sources.append(ConfigSource("managed", str(plist), dict(data) if isinstance(data, dict) else {}))
            except (OSError, plistlib.InvalidFileException, ValueError) as exc:
                m_sources.append(ConfigSource("managed", str(plist), {}, error=str(exc)[:300]))
            break  # the user-specific plist replaces the machine-wide one

    sources = [*w_sources, *g_sources, *p_sources, *s_sources, *m_sources]
    merged: dict[str, Any] = {}
    policies: dict[str, list[dict[str, Any]]] = {}
    for src in sources:
        data = {k: v for k, v in src.data.items() if k != "policies"}
        merged = _deep_merge(merged, data)
        rules = src.data.get("policies")
        if isinstance(rules, list):
            policies.setdefault(src.tier, []).extend(r for r in rules if isinstance(r, dict))
    return LayeredConfig(sources, [*g_agents, *p_agents, *s_agents], merged, policies, instructions, wk_tokens)


# ---------------------------------------------------------------------------
# Policies
# ---------------------------------------------------------------------------


def glob_match(pattern: str, value: str) -> bool:
    """opencode globbing: ``*`` matches anything (``/`` included), ``?`` one char; ``"git status *"`` also matches ``git status``."""
    if fnmatch.fnmatchcase(value, pattern):
        return True
    return pattern.endswith(" *") and value == pattern[:-2]


@dataclass
class PolicyDecision:
    effect: str  # allow | deny
    tier: str = ""
    rule: dict[str, Any] | None = None

    @property
    def allowed(self) -> bool:
        return self.effect != "deny"

    def reason(self, action: str, resource: str) -> str:
        if self.allowed:
            return ""
        return f"Blocked by configuration policy ({self.tier}: {action} {resource})"


def evaluate_policy(
    policies: dict[str, list[dict[str, Any]]],
    action: str,
    resource: str,
    extra_tiers: dict[str, list[dict[str, Any]]] | None = None,
) -> PolicyDecision:
    """Each tier decides by its last matching rule; a deny from any tier wins (higher tiers reported first)."""
    tiers = {**policies, **(extra_tiers or {})}
    for tier in reversed([*TIER_ORDER, "crowdcode"]):
        verdict: dict[str, Any] | None = None
        for rule in tiers.get(tier, []):
            if glob_match(str(rule.get("action", "")), action) and glob_match(str(rule.get("resource", "*")), resource):
                verdict = rule
        if verdict is not None and verdict.get("effect") == "deny":
            return PolicyDecision("deny", tier, verdict)
    return PolicyDecision("allow")


# ---------------------------------------------------------------------------
# Variable substitution (only when building a client)
# ---------------------------------------------------------------------------

_VAR = re.compile(r"\{(env|file):([^}]+)\}")


def substitute(value: Any, base_dir: str = "", env: dict[str, str] | None = None) -> Any:
    """Replace {env:NAME} (wellknown login tokens first, then the process environment) and {file:path}."""
    if isinstance(value, dict):
        return {k: substitute(v, base_dir, env) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, base_dir, env) for v in value]
    if not isinstance(value, str):
        return value

    def _rep(m: re.Match[str]) -> str:
        kind, arg = m.group(1), m.group(2).strip()
        if kind == "env":
            return (env or {}).get(arg) or os.environ.get(arg, "")
        p = Path(os.path.expanduser(arg))
        if not p.is_absolute() and base_dir:
            p = Path(base_dir) / p
        try:
            return p.read_text("utf-8").strip()
        except OSError:
            return ""

    return _VAR.sub(_rep, value)


def source_dir_for_provider(cfg: LayeredConfig, provider_id: str) -> str:
    """The directory of the highest source that defines the provider ({file:} paths are relative to it)."""
    base = ""
    for src in cfg.sources:
        if provider_id in providers_block(src.data):
            base = src.base_dir
    return base
