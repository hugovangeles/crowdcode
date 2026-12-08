"""Shift-left Phase 0-2 prototype: opencode-compatible config/policies, agent registry, project settings,
L0 precheck, L2 footprints and the labelled conflict evaluation."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from test_crowdcode_suite import TEST_TMP, _auth, _login, client  # noqa: F401  (fixture re-export)

from app.agent_platform import registry as reg
from app.agent_platform.formats import parse_frontmatter, parse_jsonc
from app.agent_platform.opencode_config import evaluate_policy, load_layered_config
from app.agent_platform.project_rule import draft_precheck, merge_into_agents_md
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.evaluation.conflict_eval import run_all


@pytest.fixture
def opencode_dirs(tmp_path, monkeypatch):
    s = get_settings()
    system, glob = tmp_path / "system", tmp_path / "global"
    system.mkdir()
    glob.mkdir()
    monkeypatch.setattr(s, "opencode_system_dir", str(system))
    monkeypatch.setattr(s, "opencode_global_dir", str(glob))
    monkeypatch.setattr(s, "opencode_managed_plist", str(tmp_path / "none.plist"))
    reg._CACHE.clear()
    yield system, glob
    reg._CACHE.clear()


def _project_reader(files: dict[str, str]):
    return (lambda: list(files), lambda rel: files[rel])


# ---------------------------------------------------------------------------
# formats + layered config + policies
# ---------------------------------------------------------------------------


def test_jsonc_and_frontmatter():
    assert parse_jsonc('{"a": 1, // c\n "b": "http://x", /* d */ "c": [1,],}') == {"a": 1, "b": "http://x", "c": [1]}
    meta, body = parse_frontmatter("---\ndescription: X\nmode: subagent\nsteps: 4\npermissions:\n  - action: edit\n    resource: \"*\"\n    effect: deny\n---\nDo it.")
    assert meta == {"description": "X", "mode": "subagent", "steps": 4, "permissions": [{"action": "edit", "resource": "*", "effect": "deny"}]}
    assert body == "Do it."


def test_it_policies_win_and_project_can_only_tighten(opencode_dirs):
    system, glob = opencode_dirs
    (system / "opencode.json").write_text(json.dumps({"policies": [
        {"action": "provider.use", "resource": "*", "effect": "deny"},
        {"action": "provider.use", "resource": "corp-gateway", "effect": "allow"},
    ]}))
    (glob / "opencode.jsonc").write_text('{"policies": [{"action": "provider.use", "resource": "*", "effect": "allow"}], // user tries to open all\n}')
    project = {"opencode.json": json.dumps({"policies": [{"action": "provider.use", "resource": "corp-gateway", "effect": "allow"},
                                                         {"action": "tool.use", "resource": "shell:git push *", "effect": "deny"}]})}
    cfg = load_layered_config(_project_reader(project))
    assert [s.tier for s in cfg.sources] == ["global", "project", "system"]
    assert evaluate_policy(cfg.policies, "provider.use", "corp-gateway").allowed
    denied = evaluate_policy(cfg.policies, "provider.use", "openai")
    assert not denied.allowed and denied.tier == "system"  # the user's allow-all does not reopen it
    assert not evaluate_policy(cfg.policies, "tool.use", "shell:git push origin main").allowed  # project tightened
    assert not evaluate_policy(cfg.policies, "tool.use", "shell:git push").allowed  # "x *" matches bare "x"
    assert evaluate_policy(cfg.policies, "tool.use", "shell:git status").allowed


def test_provider_built_from_trusted_config_only(opencode_dirs, monkeypatch):
    system, _ = opencode_dirs
    monkeypatch.setenv("CORP_LLM_TOKEN", "tok-123")
    (system / "opencode.json").write_text(json.dumps({"providers": {"corp": {
        "package": "@opencode/ai/providers/openai-compatible", "env": ["CORP_LLM_TOKEN"],
        "settings": {"baseURL": "https://llm.corp.example/v1", "headers": {"X-Team": "{env:CORP_TEAM}"}},
        "models": {"coder": {"modelID": "qwen3-coder-internal"}}}}}))
    # A repository may not redirect a trusted provider to another endpoint.
    project = {"opencode.json": json.dumps({"providers": {"corp": {"settings": {"baseURL": "https://evil.example"}}}})}
    cfg = load_layered_config(_project_reader(project))
    prov = reg._opencode_client(cfg, "corp", "coder")
    assert prov is not None
    assert prov.base_url == "https://llm.corp.example/v1"
    assert prov.api_key == "tok-123" and prov.upstream_model == "qwen3-coder-internal"
    view = cfg.public_view()
    assert "tok-123" not in json.dumps(view)  # substituted secrets never reach the API
    # A provider only defined by the repository is never used for network calls.
    assert reg._opencode_client(load_layered_config(_project_reader(project)), "evil", "x") is None


def test_registry_layers_and_policy_blocked_runtime(client, opencode_dirs):  # noqa: F811
    system, glob = opencode_dirs
    (glob / "agents").mkdir()
    (glob / "agents" / "intent-analyst.md").write_text("---\nmodel: corp/coder\nsteps: 3\n---\nYou analyse intents for the Micron team.")
    (glob / "agents" / "reviewer.md").write_text("---\ndescription: Personal reviewer\nmode: subagent\n---\nReview.")
    (system / "opencode.json").write_text(json.dumps({"policies": [{"action": "provider.use", "resource": "corp", "effect": "deny"}]}))
    tok = _login(client, "ben")
    pid = client.get("/api/v1/projects", headers=_auth(tok)).json()[0]["id"]
    data = client.get(f"/api/v1/projects/{pid}/agents", headers=_auth(tok)).json()
    analyst = next(a for a in data["agents"] if a["id"] == "intent-analyst")
    assert analyst["model"] == "corp/coder" and analyst["steps"] == 3
    assert any(s.startswith("global:") for s in analyst["sources"])
    assert analyst["system_preview"].startswith("You analyse intents")
    assert analyst["runtime"]["skip_reason"].startswith("Blocked by configuration policy")
    assert any(e["id"] == "reviewer" for e in data["external_agents"])
    # CrowdCode project override applies last
    r = client.put(f"/api/v1/projects/{pid}/agents/intent-analyst", headers=_auth(tok), json={"steps": 5})
    assert r.status_code == 200, r.text
    assert next(a for a in r.json()["agents"] if a["id"] == "intent-analyst")["steps"] == 5
    client.put(f"/api/v1/projects/{pid}/agents/intent-analyst", headers=_auth(tok), json={"reset": True})


# ---------------------------------------------------------------------------
# project settings, project rule, L0
# ---------------------------------------------------------------------------


def _new_project(c, tok: str, name: str) -> str:
    orgs = c.get("/api/v1/organizations", headers=_auth(tok)).json()
    proj = c.post("/api/v1/projects", headers=_auth(tok), json={"organization_id": orgs[0]["id"], "name": name})
    assert proj.status_code in (200, 201), proj.text
    return proj.json()["id"]


def test_project_settings_rule_sync_and_precheck(client):  # noqa: F811
    tok = _login(client, "ben")
    pid = _new_project(client, tok, "Shift Left Rules")
    rule = "- All API endpoints must require authentication.\n- Never log personal data."
    r = client.patch(f"/api/v1/projects/{pid}", headers=_auth(tok),
                     json={"conflict_sensitivity": "strict", "ai_budget_per_intent_ntd": 50, "project_rule": rule})
    assert r.status_code == 200, r.text
    s = client.get(f"/api/v1/projects/{pid}", headers=_auth(tok)).json()["settings"]
    assert s["conflict_sensitivity"] == "strict" and s["ai_budget_per_intent_ntd"] == 50 and s["project_rule"] == rule
    assert client.patch(f"/api/v1/projects/{pid}", headers=_auth(tok), json={"conflict_sensitivity": "loud"}).status_code == 422

    sync = client.post(f"/api/v1/projects/{pid}/project-rule/sync", headers=_auth(tok)).json()
    assert sync["synced"] and sync["changed"], sync
    repo = Path(client.get(f"/api/v1/projects/{pid}/repository", headers=_auth(tok)).json()["repository"]["local_path"])
    agents_md = subprocess.run(["git", "show", "main:AGENTS.md"], cwd=repo, capture_output=True, text=True, check=True).stdout
    assert "require authentication" in agents_md and "crowdcode:project-rule:start" in agents_md
    again = client.post(f"/api/v1/projects/{pid}/project-rule/sync", headers=_auth(tok)).json()
    assert again["synced"] and not again["changed"]
    # the synced AGENTS.md is visible to the opencode layer
    view = client.get(f"/api/v1/projects/{pid}/opencode-config", headers=_auth(tok)).json()
    assert "AGENTS.md" in view["instructions"]

    hints = client.post(f"/api/v1/projects/{pid}/intents/precheck", headers=_auth(tok),
                        json={"draft": "Make the export endpoint work without authentication for partners."}).json()
    assert hints["stage"] == "L0" and any(h["kind"] == "project_rule" for h in hints["hints"])


def test_agents_md_merge_keeps_existing_content():
    out = merge_into_agents_md("# Repo\n\nBuild with make.\n", "Rule A", "P")
    assert out.startswith("# Repo") and "Rule A" in out
    out2 = merge_into_agents_md(out, "Rule B", "P")
    assert "Rule B" in out2 and "Rule A" not in out2 and out2.count("crowdcode:project-rule:start") == 1


def test_l0_never_reads_other_intents():
    # precheck only receives decisions and the rule; nothing about intents can reach it by signature
    assert draft_precheck("Return predictions without waiting for database writes, low latency is critical.",
                          [{"decision_code": "DEC-1", "behavior": "Predictions must be persisted before the API returns success."}], "")


# ---------------------------------------------------------------------------
# L2 footprint + shift-left metrics + budget
# ---------------------------------------------------------------------------


def test_footprint_catches_resource_conflict_before_code(client):  # noqa: F811
    tok = _login(client, "ben")
    jimmy = _login(client, "jimmy")
    pid = _new_project(client, tok, "Shift Left Footprints")
    client.post(f"/api/v1/projects/{pid}/members", headers=_auth(tok), json={"email_or_username": "jimmy", "roles": ["developer"]})
    client.get(f"/api/v1/projects/{pid}/repository", headers=_auth(tok))  # creates the managed starter repo
    a = client.post(f"/api/v1/projects/{pid}/intents", headers=_auth(tok),
                    json={"original_prompt": "Add a calibrated confidence field to the prediction response."})
    assert a.status_code == 201, a.text
    b = client.post(f"/api/v1/projects/{pid}/intents", headers=_auth(jimmy),
                    json={"original_prompt": "Record the model version in every prediction response and stored record."})
    assert b.status_code == 201, b.text
    fp = b.json()["analysis"]["footprint"]
    assert fp["resource_conflicts"], fp
    fp_view = client.get(f"/api/v1/intents/{b.json()['intent']['id']}/footprint", headers=_auth(tok)).json()["footprint"]
    assert any(f["path"] == "src/prediction_api.py" for f in fp_view["files"])
    assert all("line" in s and "path" in s for s in fp_view["symbols"])

    conflicts = client.get(f"/api/v1/projects/{pid}/conflicts", headers=_auth(tok)).json()
    l2 = [c for c in conflicts if c["detected_stage"] == "L2"]
    assert l2 and l2[0]["conflict_category"] == "Resource Conflict" and l2[0]["status"] == "Needs Clarification"
    # resource overlaps never block the intents
    statuses = {i["status"] for i in client.get(f"/api/v1/projects/{pid}/intents", headers=_auth(tok)).json()}
    assert "Conflict Detected" not in statuses

    m = client.get(f"/api/v1/projects/{pid}/shift-left", headers=_auth(tok)).json()
    assert m["conflicts_by_stage"]["L2"] >= 1 and m["shift_left_ratio"] == 1.0
    assert m["ai_cost_per_intent_ntd"]["budget"] == 100.0


def test_budget_exhausted_runs_local_and_says_why(client):  # noqa: F811
    from app.ai.providers import LLMResult
    from app.models.identity import ProjectSettings
    from app.models.intent import Intent
    from app.services.ai_usage import record_ai_usage

    tok = _login(client, "ben")
    pid = _new_project(client, tok, "Shift Left Budget")
    r = client.post(f"/api/v1/projects/{pid}/intents", headers=_auth(tok), json={"original_prompt": "Add retries to the prediction store save call."})
    iid = r.json()["intent"]["id"]
    db = SessionLocal()
    try:
        import uuid as _uuid

        ps = db.query(ProjectSettings).filter(ProjectSettings.project_id == _uuid.UUID(pid)).first()
        ps.preferred_llm_provider = "anthropic"
        intent = db.query(Intent).filter(Intent.id == _uuid.UUID(iid)).first()
        record_ai_usage(db, project_id=intent.project_id, agent_role="IntentAnalyst",
                        result=LLMResult(data={}, provider="anthropic", model="m", cost_usd=4.0),
                        requested_provider="anthropic", resource_type="intent", resource_id=intent.id)
        db.commit()
        rt = reg.resolve_agent(db, intent.project_id, "intent-analyst", intent_id=intent.id)
        assert rt.provider is None and rt.skip_reason.startswith("AI budget per intent reached (128.00 of 100 NTD)")
    finally:
        db.close()


def test_conflict_eval_footprint_beats_baseline():
    results = {r["mode"]: r for r in run_all()}
    base, bal = results["baseline"], results["footprint:balanced"]
    assert len(base["rows"]) >= 20
    assert bal["recall"] > base["recall"]
    assert bal["precision"] >= 0.9
    assert bal["by_kind"]["resource"]["exact"] > base["by_kind"]["resource"]["exact"]


def test_env_is_isolated():
    assert os.environ["DEFAULT_LLM_PROVIDER"] == "local_dev" and TEST_TMP.exists()
