"""Company gateway config from <url>/.well-known/opencode (what `opencode auth login <url>` sets up),
the "auto" reasoning provider, and opencode as a coding agent."""

import json

import pytest
from test_crowdcode_suite import client  # noqa: F401  (fixture re-export)

from app.agent_platform import opencode_config as oc
from app.agent_platform import registry as reg
from app.agents.coding_agents import ADAPTER_REGISTRY
from app.core.config import get_settings

GATEWAY = "https://gateway.corp.example"
WELLKNOWN = {
    "auth": {"command": ["corpctl", "token"], "env": "CORP_TOKEN"},
    "config": {
        "model": "corp/claude-opus-5-5",
        "provider": {"corp": {
            "npm": "@ai-sdk/openai-compatible",
            "options": {"baseURL": f"{GATEWAY}/v1", "apiKey": "{env:OPENAI_API_KEY}"},
            "models": {"claude-opus-5-5": {}},
        }},
    },
}


@pytest.fixture
def wk(tmp_path, monkeypatch):
    s = get_settings()
    for d in ("system", "global"):
        (tmp_path / d).mkdir()
    monkeypatch.setattr(s, "opencode_system_dir", str(tmp_path / "system"))
    monkeypatch.setattr(s, "opencode_global_dir", str(tmp_path / "global"))
    monkeypatch.setattr(s, "opencode_managed_plist", str(tmp_path / "none.plist"))
    monkeypatch.setattr(s, "opencode_wellknown_enabled", True)
    monkeypatch.setattr(s, "opencode_wellknown_urls", "")
    auth = tmp_path / "auth.json"
    auth.write_text(json.dumps({
        GATEWAY + "/": {"type": "wellknown", "key": "DO_NOT_TRACK", "token": "1"},
        "anthropic": {"type": "api", "key": "sk-ignored"},
    }))
    monkeypatch.setattr(s, "opencode_auth_file", str(auth))
    monkeypatch.setattr(oc, "DEFAULT_DATA_DIR", tmp_path / "data")
    oc._WELLKNOWN_MEM.clear()
    reg._CACHE.clear()
    calls: list[str] = []
    docs: dict[str, object] = {f"{GATEWAY}/.well-known/opencode": WELLKNOWN}

    def fake_fetch(url, headers=None):
        calls.append(url)
        if url not in docs:
            raise ConnectionError("offline")
        return docs[url]

    monkeypatch.setattr(oc, "_fetch_json", fake_fetch)
    yield tmp_path, docs, calls
    oc._WELLKNOWN_MEM.clear()
    reg._CACHE.clear()


def test_wellknown_login_becomes_lowest_config_layer(wk, monkeypatch):
    tmp_path, _, calls = wk
    monkeypatch.setenv("OPENAI_API_KEY", "sk-gateway-key-123")
    # The user's own config still wins over the company default model.
    (tmp_path / "global" / "opencode.json").write_text(json.dumps({"model": "corp/claude-opus-5-5"}))
    cfg = oc.load_layered_config(None)
    assert [s.tier for s in cfg.sources] == ["wellknown", "global"]
    assert calls == [f"{GATEWAY}/.well-known/opencode"]
    assert cfg.env == {"DO_NOT_TRACK": "1"}
    prov = reg._opencode_client(cfg, "corp", "claude-opus-5-5")
    assert prov is not None and prov.base_url == f"{GATEWAY}/v1" and prov.api_key == "sk-gateway-key-123"
    view = cfg.public_view()
    assert [p["id"] for p in view["providers"]] == ["corp"]
    assert "sk-gateway-key-123" not in json.dumps(view)
    # Cached in memory: a second load does not hit the network.
    oc.load_layered_config(None)
    assert len(calls) == 1


def test_wellknown_offline_uses_last_copy_and_reports_error_without_one(wk):
    _, docs, _ = wk
    oc.load_layered_config(None)  # warms the disk cache
    oc._WELLKNOWN_MEM.clear()
    docs.clear()
    cfg = oc.load_layered_config(None)
    assert cfg.merged["model"] == "corp/claude-opus-5-5"
    oc._WELLKNOWN_MEM.clear()
    for f in (oc._cache_path(GATEWAY),):
        f.unlink()
    cfg = oc.load_layered_config(None)
    assert cfg.sources[0].error.startswith("ConnectionError") and "model" not in cfg.merged


def test_remote_config_and_token_substitution(wk):
    _, docs, calls = wk
    docs[f"{GATEWAY}/.well-known/opencode"] = {
        **WELLKNOWN, "remote_config": {"url": f"{GATEWAY}/cfg?u={{env:DO_NOT_TRACK}}", "headers": {"X": "{env:DO_NOT_TRACK}"}},
    }
    docs[f"{GATEWAY}/cfg?u=1"] = {"model": "corp/other"}
    cfg = oc.load_layered_config(None)
    assert f"{GATEWAY}/cfg?u=1" in calls and cfg.merged["model"] == "corp/other"


def test_extra_wellknown_urls_setting(wk, monkeypatch):
    tmp_path, _, calls = wk
    (tmp_path / "auth.json").write_text("{}")
    monkeypatch.setattr(get_settings(), "opencode_wellknown_urls", GATEWAY)
    assert oc.load_layered_config(None).merged["model"] == "corp/claude-opus-5-5"
    monkeypatch.setattr(get_settings(), "opencode_wellknown_enabled", False)
    oc._WELLKNOWN_MEM.clear()
    calls.clear()
    assert oc.load_layered_config(None).merged == {} and calls == []


def test_auto_provider_uses_opencode_model_when_present(client, wk, monkeypatch):  # noqa: F811
    from app.core.database import SessionLocal
    from app.models.identity import Project, ProjectSettings

    monkeypatch.setenv("OPENAI_API_KEY", "sk-gateway-key-123")
    db = SessionLocal()
    try:
        project = db.query(Project).first()
        ps = db.query(ProjectSettings).filter(ProjectSettings.project_id == project.id).first()
        old = ps.preferred_llm_provider
        ps.preferred_llm_provider = "auto"
        db.flush()
        rt = reg.resolve_agent(db, project.id, "intent-analyst")
        assert rt.requested == "corp/claude-opus-5-5" and rt.provider is not None and not rt.skip_reason
        oc._WELLKNOWN_MEM.clear()
        reg._CACHE.clear()
        monkeypatch.setattr(get_settings(), "opencode_wellknown_enabled", False)
        rt = reg.resolve_agent(db, project.id, "intent-analyst")
        assert rt.provider is None and rt.requested == "local_dev" and not rt.skip_reason
        ps.preferred_llm_provider = old
        db.rollback()
    finally:
        db.close()


def test_opencode_agent_gets_only_the_env_its_config_needs(wk, monkeypatch, tmp_path):
    agent = ADAPTER_REGISTRY["opencode"]
    monkeypatch.setenv("OPENAI_API_KEY", "sk-gateway-key-123")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "do-not-leak")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.corp:8080")
    env = agent._subprocess_env("")
    assert env["OPENAI_API_KEY"] == "sk-gateway-key-123" and env["HTTPS_PROXY"] == "http://proxy.corp:8080"
    assert "HOME" in env and "AWS_SECRET_ACCESS_KEY" not in env
    monkeypatch.setattr("app.agents.coding_agents.shutil.which", lambda _: None)
    assert agent.health_check().status == "unavailable"
    monkeypatch.setattr("app.agents.coding_agents.shutil.which", lambda _: "/usr/local/bin/opencode")
    monkeypatch.delenv("OPENAI_API_KEY")
    report = agent.health_check()
    assert report.status == "available" and "corp/claude-opus-5-5" in report.reason and "OPENAI_API_KEY" in report.reason


def test_opencode_agent_runs_cli_in_worktree(wk, monkeypatch, tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "opencode"
    fake.write_text('#!/bin/sh\n[ "$1" = run ] || exit 3\necho "$2" > done.txt\necho "key=$OPENAI_API_KEY"\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-gateway-key-123")
    ws = tmp_path / "ws"
    ws.mkdir()
    report = ADAPTER_REGISTRY["opencode"].implement_in_workspace(
        ws, {"decision_code": "DEC-9", "final_agreed_behavior": "add x"}, {"steps": [], "affected_files": []})
    assert "DEC-9" in (ws / "done.txt").read_text()
    assert "key=***" in report.output_log and "sk-gateway-key-123" not in report.output_log


def test_doctor_reports_missing_key_then_ready(wk, monkeypatch, capsys):
    from app import opencode_doctor

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert opencode_doctor.main([]) == 1
    assert "OPENAI_API_KEY" in capsys.readouterr().out
    monkeypatch.setenv("OPENAI_API_KEY", "sk-gateway-key-123")
    assert opencode_doctor.main([]) == 0
    out = capsys.readouterr().out
    assert "corp/claude-opus-5-5" in out and "sk-gateway-key-123" not in out
