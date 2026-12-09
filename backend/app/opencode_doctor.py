"""Check that CrowdCode can use this machine's opencode setup, and say exactly what is missing.

    .venv/bin/python -m app.opencode_doctor            # what CrowdCode sees (no network calls to the model)
    .venv/bin/python -m app.opencode_doctor --ping     # also send one tiny request through the default model
    .venv/bin/python -m app.opencode_doctor --switch-projects   # existing projects: local_dev -> auto

Exit code 0 when the default opencode model can be used, 1 otherwise. Secrets are never printed.
"""

from __future__ import annotations

import argparse
import os
import sys

from app.agent_platform.opencode_config import _auth_file, load_layered_config, providers_block, wellknown_logins
from app.agent_platform.registry import _opencode_client
from app.agents.coding_agents import ADAPTER_REGISTRY
from app.core.config import get_settings


def _ok(msg: str) -> None:
    print(f"  [ok]   {msg}")


def _bad(msg: str) -> None:
    print(f"  [!!]   {msg}")


def _info(msg: str) -> None:
    print(f"         {msg}")


def check(ping: bool = False) -> bool:
    s = get_settings()
    print("CrowdCode x opencode")
    if not s.opencode_compat_enabled:
        _bad("OPENCODE_COMPAT_ENABLED=false in .env: CrowdCode ignores opencode entirely.")
        return False

    from app.core.engine import engine_binary

    binary = engine_binary()
    (_ok if binary else _bad)(f"opencode CLI: {binary or 'not found on PATH (needed only for opencode as the coding agent)'}")

    urls, tokens = wellknown_logins()
    if urls:
        _ok(f"company config URLs: {', '.join(urls)}")
    else:
        _info(f"no `opencode auth login <url>` entries in {_auth_file()} and OPENCODE_WELLKNOWN_URLS is empty")

    cfg = load_layered_config(None)
    for src in cfg.sources:
        if src.error:
            _bad(f"{src.tier:9} {src.path}: {src.error}")
        else:
            _ok(f"{src.tier:9} {src.path}")
    if not cfg.sources:
        _bad("no opencode config found at all (company well-known, ~/.config/opencode, system or MDM)")

    providers = providers_block(cfg.merged)
    model = str(cfg.merged.get("model") or "")
    _info(f"providers: {', '.join(sorted(providers)) or '(none)'}")
    if not model:
        _bad("no default `model` in opencode config: set one, or pick a model per agent in CrowdCode")
        return False
    _ok(f"default model: {model}")

    provider_id, _, model_id = model.partition("/")
    client = _opencode_client(cfg, provider_id, model_id)
    if client is None:
        where = "only in the repository's opencode.json (not trusted for endpoints)" if provider_id in providers else "nowhere"
        _bad(f"provider '{provider_id}' has no usable baseURL: it is defined {where}")
        return False
    _ok(f"endpoint: {client.base_url}")

    needed = ADAPTER_REGISTRY["opencode"]._needed_env(cfg)  # type: ignore[attr-defined]
    missing = [n for n in needed if not (os.environ.get(n) or tokens.get(n))]
    if missing:
        _bad(f"not set in this shell: {', '.join(missing)}. Export it in ~/.zshrc (or ~/.bashrc) and restart the backend from that shell.")
        return False
    if needed:
        _ok(f"credentials present: {', '.join(needed)}")

    if ping:
        try:
            res = client.complete_json('Reply with JSON {"ok": true}.', "ping")
            _ok(f"ping: {res.model} answered in {res.latency_ms} ms")
        except Exception as exc:  # noqa: BLE001 - report any failure in plain words
            _bad(f"ping failed: {type(exc).__name__}: {str(exc)[:300]}")
            return False
    return True


def switch_projects() -> int:
    """Existing projects created before "auto" existed still say local_dev: move them to auto (not tutorials)."""
    from app.core.database import SessionLocal
    from app.models.identity import Project, ProjectSettings

    db = SessionLocal()
    try:
        rows = (
            db.query(ProjectSettings, Project)
            .join(Project, Project.id == ProjectSettings.project_id)
            .filter(ProjectSettings.preferred_llm_provider == "local_dev")
            .all()
        )
        changed = 0
        for ps, project in rows:
            if project.name.startswith("Tutorial:"):
                continue
            ps.preferred_llm_provider = "auto"
            changed += 1
            print(f"  {project.name}: local_dev -> auto")
        db.commit()
        return changed
    finally:
        db.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.opencode_doctor", description=__doc__.split("\n")[0])
    ap.add_argument("--ping", action="store_true", help="send one small request through the default model")
    ap.add_argument("--switch-projects", action="store_true", help="set existing non-tutorial projects from local_dev to auto")
    args = ap.parse_args(argv)
    ok = check(ping=args.ping)
    if args.switch_projects:
        print(f"Switched {switch_projects()} project(s) to auto.")
    print("Ready: CrowdCode will use opencode's model." if ok else "Not ready yet: fix the [!!] lines above.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
