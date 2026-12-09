"""Agent sessions: multi-turn coding in a worktree, Claim Guard / drift alerts in realtime, hand-off to the merge gate."""

import json
import subprocess
import uuid
from pathlib import Path

from test_crowdcode_suite import _auth, _login, client  # noqa: F401  (fixture re-export)
from test_shift_left import _new_project

from app.ai.chat_stream import TurnResult
from app.core.database import SessionLocal
from app.models.agent_session import AgentSession
from app.models.identity import ProjectSettings
from app.models.repository import Repository
from app.services import agent_session as svc
from app.services.claims import change_shape, drift_watcher, overlaps


def _events(resp) -> list[dict]:
    assert resp.status_code == 200, resp.text
    return [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]


def _say(client, tok, sid, text):  # noqa: F811
    return _events(client.post(f"/api/v1/sessions/{sid}/messages", headers=_auth(tok), json={"content": text}))


def _setup(client, name, manual=False):  # noqa: F811
    ben, jimmy = _login(client, "ben"), _login(client, "jimmy")
    pid = _new_project(client, ben, name)
    if manual:  # the hand-off + approval flow (projects auto-merge by default)
        r = client.patch(f"/api/v1/projects/{pid}", headers=_auth(ben), json={"auto_merge": False})
        assert r.status_code == 200, r.text
    client.post(f"/api/v1/projects/{pid}/members", headers=_auth(ben), json={"email_or_username": "jimmy", "roles": ["developer"]})
    client.get(f"/api/v1/projects/{pid}/repository", headers=_auth(ben))
    return ben, jimmy, pid


def test_change_shape_and_overlap():
    base = "def a():\n    return 1\n\n\ndef b():\n    return 2\n"
    s1 = change_shape(base, base.replace("return 1", "return 10"), "x.py")
    s2 = change_shape(base, base.replace("return 2", "return 20"), "x.py")
    assert s1.ranges == [[2, 2]] and s1.symbols == ["a()"] and s2.symbols == ["b()"]
    assert overlaps(s1.ranges, s2.ranges) is None
    css = "#site-header { background: #fff; }\n.headline { font-size: 2rem; }\n"
    assert change_shape(css, css.replace("#fff", "#000"), "style.css").symbols == ["#site-header"]


def test_offline_session_edits_and_realtime_claims(client):  # noqa: F811
    ben, jimmy, pid = _setup(client, "Sessions Offline", manual=True)
    r = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(ben), json={})
    assert r.status_code == 201, r.text
    s_ben = r.json()
    assert s_ben["branch_name"].startswith("crowdcode/session-") and s_ben["intent"] is None

    # First message: becomes the intent (L1/L2), then the offline agent searches the repo.
    ev = _say(client, ben, s_ben["id"], "Return the prediction label in upper case from the predict function.")
    kinds = [e["type"] for e in ev]
    assert "event" in kinds and kinds[-1] == "done", kinds
    intent_ev = next(e["event"] for e in ev if e["type"] == "event" and e["event"]["type"] == "intent")
    assert intent_ev["status"] in {"Ready", "Draft"}
    agent = next(e for e in ev if e["type"] == "agent")
    assert agent["offline"] is True and agent["reason"]
    assert any(e["type"] == "tool_call" and e["name"] == "grep" for e in ev)

    # Explicit edit instruction -> real file change in the worktree, diff streamed back.
    ev = _say(client, ben, s_ben["id"], 'in src/prediction_api.py replace `label = "positive" if score >= 0.5 else "negative"` with `label = ("positive" if score >= 0.5 else "negative").upper()`')
    res = next(e for e in ev if e["type"] == "tool_result" and e["name"] == "edit_file")
    assert not res["is_error"], res
    assert "+    label = (\"positive\"" in res["diff"]
    files = next(e for e in ev if e["type"] == "files")["files"]
    assert files == [{"path": "src/prediction_api.py", "status": "modified", "added": 1, "removed": 1}]

    # Jimmy starts a session on the same line.
    s_j = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(jimmy), json={"title": "Lower threshold"}).json()
    _say(client, jimmy, s_j["id"], "Lower the positive threshold of the predict function to 0.4.")
    ev = _say(client, jimmy, s_j["id"], 'in src/prediction_api.py replace "score >= 0.5" with "score >= 0.4"')
    res = next(e for e in ev if e["type"] == "tool_result" and e["name"] == "edit_file")
    assert not res["is_error"] and any("Claim Guard warning (L4)" in g for g in res["guard"]), res  # balanced: warn, allow
    alerts = [e["alert"] for e in ev if e["type"] == "alert"]
    assert any(a["kind"] == "same_lines" and a["path"] == "src/prediction_api.py" for a in alerts), alerts

    # Both sides see it: Ben's session got the alert too, in his transcript.
    ben_view = client.get(f"/api/v1/sessions/{s_ben['id']}", headers=_auth(ben)).json()
    assert any(a["kind"] == "same_lines" for a in ben_view["alerts"])
    assert any(m["role"] == "event" and m["blocks"][0].get("kind") == "same_lines" for m in ben_view["messages"])
    # ... and the two intents share a conflict case (L4 opens one unless L1/L2 already did).
    conflicts = client.get(f"/api/v1/projects/{pid}/conflicts", headers=_auth(ben)).json()
    assert conflicts and conflicts[0]["detected_stage"] in {"L1", "L2", "L4"}, conflicts

    # Teammates see the claim board, never the conversation.
    peek = client.get(f"/api/v1/sessions/{s_ben['id']}", headers=_auth(jimmy)).json()
    assert peek["readonly"] and "messages" not in peek and peek["claims"][0]["path"] == "src/prediction_api.py"
    board = client.get(f"/api/v1/projects/{pid}/claims", headers=_auth(jimmy)).json()["claims"]
    assert {c["session_id"] for c in board} == {s_ben["id"], s_j["id"]}

    # Strict sensitivity: the same overlap is held until the person allows it.
    db = SessionLocal()
    try:
        db.query(ProjectSettings).filter(ProjectSettings.project_id == uuid.UUID(pid)).one().conflict_sensitivity = "strict"
        db.commit()
    finally:
        db.close()
    ev = _say(client, jimmy, s_j["id"], 'in src/prediction_api.py replace "score >= 0.4" with "score >= 0.45"')
    res = next(e for e in ev if e["type"] == "tool_result" and e["name"] == "edit_file")
    assert res["is_error"] and res.get("blocked") and "strict" in res["content"]
    client.post(f"/api/v1/sessions/{s_j['id']}/allow", headers=_auth(jimmy), json={"path": "src/prediction_api.py"})
    ev = _say(client, jimmy, s_j["id"], 'in src/prediction_api.py replace "score >= 0.4" with "score >= 0.45"')
    assert not next(e for e in ev if e["type"] == "tool_result" and e["name"] == "edit_file")["is_error"]


def test_drift_watcher_and_handoff_to_merge_gate(client, monkeypatch):  # noqa: F811
    ben, _jimmy, pid = _setup(client, "Sessions Handoff", manual=True)
    sid = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(ben), json={}).json()["id"]

    # A model that edits a file over two steps (tool call, then a final answer), with a thinking block to pass back.
    calls: list[list[dict]] = []

    def fake_stream(provider, system, messages, tools, emit, should_stop=lambda: False):
        calls.append(messages)
        if not any(b.get("type") == "tool_result" for b in messages[-1]["content"]):
            emit("text", {"delta": "Adding a README section."})
            return TurnResult(blocks=[
                {"type": "thinking", "thinking": "plan", "signature": "sig-1"},
                {"type": "text", "text": "Adding a README section."},
                {"type": "tool_use", "id": "tu_1", "name": "edit_file",
                 "input": {"path": "README.md", "old_string": "Changes enter", "new_string": "Sessions hand off here. Changes enter"}},
            ], stop_reason="tool_use", prompt_tokens=100, completion_tokens=20, cost_usd=0.001)
        emit("text", {"delta": "Done."})
        return TurnResult(blocks=[{"type": "text", "text": "Done."}], stop_reason="end_turn", prompt_tokens=150, completion_tokens=5, cost_usd=0.001)

    class FakeProvider:
        name, model = "anthropic", "claude-opus-5-5"

    real_resolve = svc.resolve_session_agent

    def fake_resolve(db, project_id, intent_id=None, model_ref=""):
        rt = real_resolve(db, project_id, intent_id=intent_id, model_ref=model_ref)
        rt.provider = FakeProvider()
        return rt

    monkeypatch.setattr(svc, "stream_turn", fake_stream)
    monkeypatch.setattr(svc, "supports_sessions", lambda p: True)
    monkeypatch.setattr(svc, "resolve_session_agent", fake_resolve)

    ev = _say(client, ben, sid, "Document in the README that agent sessions hand off their changes to the merge gate.")
    assert [e["name"] for e in ev if e["type"] == "tool_result"] == ["edit_file"]
    assert len(calls) == 2
    sent_back = calls[1][-2]  # the assistant turn as sent on the second request
    assert sent_back["role"] == "assistant" and sent_back["content"][0] == {"type": "thinking", "thinking": "plan", "signature": "sig-1"}
    assert calls[1][-1]["content"][0]["type"] == "tool_result" and "_diff" not in calls[1][-1]["content"][0]
    view = client.get(f"/api/v1/sessions/{sid}", headers=_auth(ben)).json()
    assert view["usage"]["prompt_tokens"] == 250 and view["files"][0]["path"] == "README.md"

    # Someone lands a commit on main that touches the same file -> the Drift Watcher raises it.
    db = SessionLocal()
    try:
        repo = db.query(Repository).filter(Repository.project_id == uuid.UUID(pid)).one()
        rp = Path(repo.local_path)
    finally:
        db.close()
    readme = (rp / "README.md").read_text()
    (rp / "README.md").write_text(readme.replace("# Sessions Handoff", "# Sessions Handoff (v2)"))
    subprocess.run(["git", "commit", "-am", "hotfix"], cwd=rp, check=True, capture_output=True)
    drift_watcher.tick()
    view = client.get(f"/api/v1/sessions/{sid}", headers=_auth(ben)).json()
    drift = [a for a in view["alerts"] if a["kind"] == "upstream_changed"]
    assert drift and drift[0]["action"] == "sync" and drift[0]["severity"] == "medium", view["alerts"]  # different lines
    r = client.post(f"/api/v1/sessions/{sid}/sync", headers=_auth(ben))
    assert r.status_code == 200 and r.json()["result"]["status"] == "synced", r.text
    assert not any(a["kind"] == "upstream_changed" for a in r.json()["session"]["alerts"])
    assert r.json()["session"]["files"][0]["path"] == "README.md"

    # Hand off: Ben is admin, so the intent is approved and queued with the session hand-off adapter.
    r = client.post(f"/api/v1/sessions/{sid}/handoff", headers=_auth(ben))
    assert r.status_code == 200, r.text
    out = r.json()["result"]
    assert out["next"] == "queued", out
    r = client.post(f"/api/v1/execution-tasks/{out['task_id']}/run", headers=_auth(ben), json={})
    assert r.status_code == 200, r.text
    task = r.json()
    assert task["assigned_agent"] == "agent_session" and task["status"] == "Awaiting Merge", task
    db = SessionLocal()
    try:
        assert db.query(AgentSession).filter(AgentSession.id == uuid.UUID(sid)).one().status == "handed_off"
    finally:
        db.close()


def test_session_agent_uses_a_real_model_even_when_the_project_is_offline(client, monkeypatch):  # noqa: F811
    """A local_dev project still gets a model for sessions when an Integrations/env key exists; never a silent offline agent."""
    from app.agent_platform import registry
    from app.ai.providers import AnthropicProvider
    from app.core.database import SessionLocal
    from app.models.identity import Project

    db = SessionLocal()
    try:
        project = db.query(Project).first()
        rt = registry.resolve_session_agent(db, project.id)
        assert rt.provider is None and "opencode auth login" in rt.skip_reason

        monkeypatch.setattr(registry, "resolve_external_provider",
                            lambda name, configs: AnthropicProvider("sk-test", "claude-opus-5-5") if name == "anthropic" else None)
        rt = registry.resolve_session_agent(db, project.id)
        assert isinstance(rt.provider, AnthropicProvider) and rt.requested == "anthropic:claude-opus-5-5"
    finally:
        db.close()


def test_session_model_pick_is_used_on_the_next_turn(client, monkeypatch):  # noqa: F811
    """A model picked in the session header wins over the project default; a ref without a key explains itself."""
    from app.agent_platform import registry
    from app.ai.providers import OpenAIProvider
    from app.core.database import SessionLocal
    from app.models.identity import Project

    db = SessionLocal()
    try:
        project = db.query(Project).first()
        rt = registry.resolve_session_agent(db, project.id, model_ref="openai:gpt-6.2-sol")
        assert rt.provider is None and "pick another model" in rt.skip_reason

        monkeypatch.setattr(registry, "resolve_external_provider",
                            lambda name, configs: OpenAIProvider("sk-test", "gpt-4o-mini") if name == "openai" else None)
        rt = registry.resolve_session_agent(db, project.id, model_ref="openai:gpt-6.2-sol")
        assert rt.provider.model == "gpt-6.2-sol" and rt.provider.upstream_model == "gpt-6.2-sol"
    finally:
        db.close()


def test_integration_model_can_change_without_reentering_the_key(client):  # noqa: F811
    ben, _, pid = _setup(client, "Model pick")
    url = f"/api/v1/projects/{pid}/integrations"
    client.post(url, headers=_auth(ben), json={"provider_type": "llm", "provider_name": "openai", "secret_value": "sk-test-123456"})
    client.post(url, headers=_auth(ben), json={"provider_type": "llm", "provider_name": "openai", "config_public": {"model": "gpt-6.2-sol"}})
    row = next(r for r in client.get(url, headers=_auth(ben)).json() if r["provider_name"] == "openai")
    assert row["model"] == "gpt-6.2-sol" and row["masked_secret"] and row["status"] == "connected"

    sid = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(ben), json={}).json()["id"]
    out = client.patch(f"/api/v1/sessions/{sid}", headers=_auth(ben), json={"model_ref": "openai:gpt-6.2-sol"}).json()
    assert out["model_ref"] == "openai:gpt-6.2-sol"
