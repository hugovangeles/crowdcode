"""Read the opencode configuration hierarchy so CrowdCode follows the same providers, policies and agents.

Sources, lowest to highest precedence (matching opencode):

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
import os
import plistlib
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.agent_platform.formats import parse_frontmatter, parse_jsonc
from app.core.config import get_settings
from app.core.logging import logger

TIER_ORDER = ["global", "project", "system", "managed"]  # low -> high precedence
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


def load_layered_config(project_reader: ProjectReader | None = None) -> LayeredConfig:
    if not get_settings().opencode_compat_enabled:
        return LayeredConfig([], [], {}, {})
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

    sources = [*g_sources, *p_sources, *s_sources, *m_sources]
    merged: dict[str, Any] = {}
    policies: dict[str, list[dict[str, Any]]] = {}
    for src in sources:
        data = {k: v for k, v in src.data.items() if k != "policies"}
        merged = _deep_merge(merged, data)
        rules = src.data.get("policies")
        if isinstance(rules, list):
            policies.setdefault(src.tier, []).extend(r for r in rules if isinstance(r, dict))
    return LayeredConfig(sources, [*g_agents, *p_agents, *s_agents], merged, policies, instructions)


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


def substitute(value: Any, base_dir: str = "") -> Any:
    if isinstance(value, dict):
        return {k: substitute(v, base_dir) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, base_dir) for v in value]
    if not isinstance(value, str):
        return value

    def _rep(m: re.Match[str]) -> str:
        kind, arg = m.group(1), m.group(2).strip()
        if kind == "env":
            return os.environ.get(arg, "")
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
