"""opencode-style conflict handling for agent sessions: checkpoints/undo, redo on top of main, L5 back to the session."""

import subprocess
import uuid
from pathlib import Path

from test_agent_sessions import _say, _setup
from test_crowdcode_suite import _auth, client  # noqa: F401  (fixture re-export)

from app.agent_platform import registry
from app.ai.chat_stream import TurnResult
from app.core.database import SessionLocal
from app.models.agent_session import AgentSession
from app.models.conflict import Conflict
from app.models.intent import Intent
from app.models.repository import Repository
from app.services import agent_session as svc


class FakeProvider:
    name, model = "anthropic", "claude-opus-5-5"


def _model(monkeypatch, steps):
    """A fake model: each call pops the next list of blocks (tool calls or a final text)."""
    queue = list(steps)

    def fake_stream(provider, system, messages, tools, emit, should_stop=lambda: False):
        blocks = queue.pop(0) if queue else [{"type": "text", "text": "Done."}]
        uses = [b for b in blocks if b["type"] == "tool_use"]
        return TurnResult(blocks=blocks, stop_reason="tool_use" if uses else "end_turn")

    real = registry.resolve_session_agent

    def fake_resolve(db, project_id, intent_id=None, model_ref=""):
        rt = real(db, project_id, intent_id=intent_id, model_ref=model_ref)
        rt.provider, rt.skip_reason = FakeProvider(), ""
        return rt

    monkeypatch.setattr(svc, "stream_turn", fake_stream)
    monkeypatch.setattr(svc, "supports_sessions", lambda p: True)
    monkeypatch.setattr(svc, "resolve_session_agent", fake_resolve)
    monkeypatch.setattr(registry, "resolve_session_agent", fake_resolve)
    return queue


def _repo_path(pid: str) -> Path:
    db = SessionLocal()
    try:
        return Path(db.query(Repository).filter(Repository.project_id == uuid.UUID(pid)).one().local_path)
    finally:
        db.close()


def _wt(sid: str) -> Path:
    db = SessionLocal()
    try:
        return Path(db.query(AgentSession).filter(AgentSession.id == uuid.UUID(sid)).one().worktree_path)
    finally:
        db.close()


def _edit(path, old, new):
    return [{"type": "tool_use", "id": f"tu_{uuid.uuid4().hex[:6]}", "name": "edit_file",
             "input": {"path": path, "old_string": old, "new_string": new}}]


def test_undo_redo_on_main_and_contradiction(client, monkeypatch):  # noqa: F811
    ben, _jimmy, pid = _setup(client, "Rebase Demo", manual=True)
    sid = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(ben), json={}).json()["id"]
    rp, wt = _repo_path(pid), _wt(sid)
    title_line = (rp / "README.md").read_text().splitlines()[0]

    # Turn 1 edits the README title; a stray new file appears too.
    _model(monkeypatch, [_edit("README.md", title_line, title_line + " - by Ben"), [{"type": "text", "text": "Renamed."}]])
    _say(client, ben, sid, "Add the author name to the README title so readers know who maintains it.")
    assert (wt / "README.md").read_text().startswith(title_line + " - by Ben")
    (wt / "scratch.txt").write_text("temp")

    # Turn 2, then Undo: files back to after turn 1, turn 2 gone from the conversation (opencode revert).
    _model(monkeypatch, [_edit("README.md", " - by Ben", " - by Ben Chen"), [{"type": "text", "text": "ok"}]])
    _say(client, ben, sid, "Use the full name.")
    assert "Ben Chen" in (wt / "README.md").read_text()
    r = client.post(f"/api/v1/sessions/{sid}/undo", headers=_auth(ben))
    assert r.status_code == 200, r.text
    assert r.json()["result"]["text"] == "Use the full name."
    assert "Ben Chen" not in (wt / "README.md").read_text() and "- by Ben" in (wt / "README.md").read_text()
    assert not any("Use the full name" in str(m["blocks"]) for m in r.json()["session"]["messages"])
    assert (wt / "scratch.txt").exists()  # it existed before turn 2, so it stays
    (wt / "scratch.txt").unlink()

    # A teammate's change lands on main, on the same line.
    (rp / "README.md").write_text((rp / "README.md").read_text().replace(title_line, title_line + " (v2)", 1))
    subprocess.run(["git", "commit", "-am", "Rename project to v2"], cwd=rp, check=True, capture_output=True)

    # Sync: plain merge conflicts -> the session moves onto main and asks the agent to redo (no abort, no manual merge).
    r = client.post(f"/api/v1/sessions/{sid}/sync", headers=_auth(ben))
    assert r.status_code == 200, r.text
    res, view = r.json()["result"], r.json()["session"]
    assert res["status"] == "needs_agent" and res["files"] == ["README.md"], res
    assert "<<<<<<< " in (wt / "README.md").read_text()
    assert view["redo"] and "Rename project to v2" in view["redo"]["prompt"] and view["can_undo"]

    # Undo the sync: back to the old base, no markers, the change intact.
    r = client.post(f"/api/v1/sessions/{sid}/undo", headers=_auth(ben))
    assert r.status_code == 200 and r.json()["session"]["redo"] is None
    text = (wt / "README.md").read_text()
    assert "<<<<<<<" not in text and "- by Ben" in text and "(v2)" not in text

    # Sync again and let the agent redo it on top: keeps both changes.
    res = client.post(f"/api/v1/sessions/{sid}/sync", headers=_auth(ben)).json()["result"]
    assert res["status"] == "needs_agent"
    resolved = (rp / "README.md").read_text().replace(title_line + " (v2)", title_line + " (v2) - by Ben", 1)
    _model(monkeypatch, [[{"type": "tool_use", "id": "tu_w", "name": "write_file", "input": {"path": "README.md", "content": resolved}}],
                         [{"type": "text", "text": "Kept v2 and the author."}]])
    _say(client, ben, sid, res["prompt"])
    text = (wt / "README.md").read_text()
    assert "<<<<<<<" not in text and "(v2) - by Ben" in text
    view = client.get(f"/api/v1/sessions/{sid}", headers=_auth(ben)).json()
    assert view["redo"] is None and view["files"][0]["path"] == "README.md"

    # A real contradiction is handed to the team, not resolved by the agent.
    _model(monkeypatch, [[{"type": "tool_use", "id": "tu_c", "name": "report_intent_conflict",
                           "input": {"explanation": "v2 removes the author line; this session adds it."}}],
                         [{"type": "text", "text": "Opened a conflict."}]])
    _say(client, ben, sid, "Check again whether both changes can hold.")
    db = SessionLocal()
    try:
        s = db.query(AgentSession).filter(AgentSession.id == uuid.UUID(sid)).one()
        assert db.query(Intent).filter(Intent.id == s.intent_id).one().status == "Conflict Detected"
        c = db.query(Conflict).filter(Conflict.project_id == uuid.UUID(pid), Conflict.detected_stage == "L5").one()
        assert c.detected_by == "build-agent"
    finally:
        db.close()


def test_merge_gate_conflict_goes_back_to_the_session(client, monkeypatch):  # noqa: F811
    ben, _jimmy, pid = _setup(client, "Rebase Gate", manual=True)
    sid = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(ben), json={}).json()["id"]
    rp = _repo_path(pid)
    title_line = (rp / "README.md").read_text().splitlines()[0]
    _model(monkeypatch, [_edit("README.md", title_line, title_line + " - by Ben"), [{"type": "text", "text": "Done."}]])
    _say(client, ben, sid, "Add the author name to the README title so readers know who maintains it.")

    out = client.post(f"/api/v1/sessions/{sid}/handoff", headers=_auth(ben)).json()["result"]
    task = client.post(f"/api/v1/execution-tasks/{out['task_id']}/run", headers=_auth(ben), json={}).json()
    assert task["status"] == "Awaiting Merge", task
    pr_id = task["pull_request_id"]

    # Main moves on the same line before the merge.
    (rp / "README.md").write_text((rp / "README.md").read_text().replace(title_line, title_line + " (v2)", 1))
    subprocess.run(["git", "commit", "-am", "Rename project to v2"], cwd=rp, check=True, capture_output=True)
    client.post(f"/api/v1/pull-requests/{pr_id}/approve", headers=_auth(ben))
    merged = client.post(f"/api/v1/pull-requests/{pr_id}/merge", headers=_auth(ben)).json()
    assert merged.get("conflict") is True, merged

    # Resolve with agent: the hand-off goes back to its session, rebased, with a redo request.
    r = client.post(f"/api/v1/execution-tasks/{out['task_id']}/resolve-with-agent", headers=_auth(ben))
    assert r.status_code == 200, r.text
    assert r.json()["session"]["status"] == "active" and r.json()["result"]["status"] == "needs_agent"
    assert "merge gate" in r.json()["result"]["prompt"]

    wt = _wt(sid)
    resolved = (rp / "README.md").read_text().replace(title_line + " (v2)", title_line + " (v2) - by Ben", 1)
    _model(monkeypatch, [[{"type": "tool_use", "id": "tu_w", "name": "write_file", "input": {"path": "README.md", "content": resolved}}],
                         [{"type": "text", "text": "Redone."}]])
    _say(client, ben, sid, r.json()["result"]["prompt"])
    assert "<<<<<<<" not in (wt / "README.md").read_text()

    # Hand off again: the same task runs again (it no longer stays stuck on the conflict), then merges.
    again = client.post(f"/api/v1/sessions/{sid}/handoff", headers=_auth(ben)).json()["result"]
    assert again["task_id"] == out["task_id"]
    task = client.post(f"/api/v1/execution-tasks/{out['task_id']}/run", headers=_auth(ben), json={}).json()
    assert task["status"] == "Awaiting Merge", (task.get("error_details"), task.get("logs", [])[-3:])
    pr2 = task["pull_request_id"]
    client.post(f"/api/v1/pull-requests/{pr2}/approve", headers=_auth(ben))
    merged = client.post(f"/api/v1/pull-requests/{pr2}/merge", headers=_auth(ben)).json()
    assert merged["merged"] is True, merged
    assert "(v2) - by Ben" in (rp / "README.md").read_text() or "(v2) - by Ben" in subprocess.run(
        ["git", "show", "HEAD:README.md"], cwd=rp, capture_output=True, text=True).stdout


def test_auto_merge_ships_each_turn_and_the_session_goes_on(client, monkeypatch):  # noqa: F811
    """Default: a finished turn with changes ships by itself (no hand-off, no approval), lands on main, and the
    session continues from the new main; the next turn ships again as a new run of the same decision."""
    from app.models.execution import ExecutionTask

    ben, _jimmy, pid = _setup(client, "Auto Merge")
    assert client.get(f"/api/v1/projects/{pid}", headers=_auth(ben)).json()["settings"]["auto_merge"] is True
    sid = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(ben), json={}).json()["id"]
    rp = _repo_path(pid)
    title_line = (rp / "README.md").read_text().splitlines()[0]

    def tasks():
        db = SessionLocal()
        try:
            return [(str(t.id), t.status) for t in db.query(ExecutionTask).filter(ExecutionTask.project_id == uuid.UUID(pid))
                    .order_by(ExecutionTask.created_at).all()]
        finally:
            db.close()

    def run(task_id):
        return client.post(f"/api/v1/execution-tasks/{task_id}/run", headers=_auth(ben), json={}).json()

    _model(monkeypatch, [_edit("README.md", title_line, title_line + " - by Ben"), [{"type": "text", "text": "Done."}]])
    ev = _say(client, ben, sid, "Add the author name to the README title so readers know who maintains it.")
    assert any(e["type"] == "status" and "automatically" in e.get("text", "") for e in ev), ev
    (tid, status), = tasks()
    assert status == "Queued"
    assert run(tid)["status"] == "Completed"
    assert (rp / "README.md").read_text().startswith(title_line + " - by Ben")  # on main, no click

    view = client.get(f"/api/v1/sessions/{sid}", headers=_auth(ben)).json()
    assert view["status"] == "active" and view["files"] == [], view
    assert any((m.get("event") or {}).get("type") == "merged" or "Merged into" in str(m) for m in view["messages"])

    # The conversation simply goes on; the next change ships too.
    _model(monkeypatch, [_edit("README.md", title_line + " - by Ben", title_line + " - by Ben Lin"), [{"type": "text", "text": "Done."}]])
    _say(client, ben, sid, "Use the full name.")
    assert len(tasks()) == 2 and tasks()[1][1] == "Queued"
    t2 = run(tasks()[1][0])
    assert t2["status"] == "Completed", t2
    assert (rp / "README.md").read_text().startswith(title_line + " - by Ben Lin")


def test_later_turn_that_reverses_a_teammates_merged_change_opens_a_conflict(client, monkeypatch):  # noqa: F811
    """Ben enlarges the title in a follow-up turn and it merges; Jimmy then asks to shrink it. The per-turn L1 check
    sees Ben's session requests (merged ones too), opens a conflict, and Jimmy's change is not auto-merged."""
    from app.ai.providers import LLMResult
    from app.models.execution import ExecutionTask
    from app.services import turn_check

    ben, jimmy, pid = _setup(client, "Turn Conflict")
    rp = _repo_path(pid)
    title_line = (rp / "README.md").read_text().splitlines()[0]
    seen: list[dict] = []

    def fake_detect(new, existing, state, **kw):
        seen.append({"new": new, "existing": existing})
        hit = [e["id"] for e in existing if "bigger" in e["original_prompt"] and "smaller" in new["original_prompt"]]
        data = {"relationship": "conflict" if hit else "compatible", "conflicting_intent_ids": hit, "confidence_score": 0.9,
                "topic": "Title size", "summary": "Bigger vs smaller title.", "severity": "High", "options": []}
        return LLMResult(data=data, provider="openai", model="gpt-test")

    monkeypatch.setattr(turn_check, "effective_llm_choice", lambda db, pid: "openai:gpt-test")
    monkeypatch.setattr(turn_check, "detect_semantic_conflict", fake_detect)

    # Ben: first a README note, then (follow-up turn) "make the title bigger"; it merges.
    sid_b = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(ben), json={}).json()["id"]
    _model(monkeypatch, [[{"type": "text", "text": "Sure."}]])
    _say(client, ben, sid_b, "Polish the README so newcomers understand the project.")
    _model(monkeypatch, [_edit("README.md", title_line, title_line.upper()), [{"type": "text", "text": "Bigger."}]])
    _say(client, ben, sid_b, "Make the README title bigger.")
    db = SessionLocal()
    task = db.query(ExecutionTask).filter(ExecutionTask.project_id == uuid.UUID(pid)).one()
    db.close()
    assert client.post(f"/api/v1/execution-tasks/{task.id}/run", headers=_auth(ben), json={}).json()["status"] == "Completed"

    # Jimmy: "make the title smaller" in his own session.
    sid_j = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(jimmy), json={}).json()["id"]
    _model(monkeypatch, [_edit("README.md", title_line.upper(), title_line.lower()), [{"type": "text", "text": "Smaller."}]])
    ev = _say(client, jimmy, sid_j, "Make the README title smaller.")
    alerts = [e["event"] for e in ev if e["type"] == "event" and e["event"].get("kind") == "intent_conflict"]
    assert alerts and "contradicts" in alerts[0]["title"], [e for e in ev if e["type"] == "event"]
    assert any("bigger" in x["original_prompt"] and x["status"] == "merged" for s in seen for x in s["existing"])

    db = SessionLocal()
    try:
        j = db.query(AgentSession).filter(AgentSession.id == uuid.UUID(sid_j)).one()
        assert db.query(Intent).filter(Intent.id == j.intent_id).one().status == "Conflict Detected"
        assert j.status == "active"  # not shipped
        assert db.query(ExecutionTask).filter(ExecutionTask.project_id == uuid.UUID(pid)).count() == 1
        b = db.query(AgentSession).filter(AgentSession.id == uuid.UUID(sid_b)).one()
        assert db.query(Intent).filter(Intent.id == b.intent_id).one().status == "Completed"  # the merge stands
        assert db.query(Conflict).filter(Conflict.project_id == uuid.UUID(pid)).count() == 1
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Rebase first: mechanical conflicts without the agent, resolve before redo
# ---------------------------------------------------------------------------


def test_mechanical_merge_resolves_only_mechanical_hunks():
    from app.services.session_rebase import mechanical_merge, resolve_hunk

    base = "import a\n\nroutes = [\n    'home',\n]\n"
    ours = "import a\nimport b\n\nroutes = [\n    'home',\n    'billing',\n]\n"
    theirs = "import a\nimport c\n\nroutes = [\n    'home',\n    'profile',\n]\n"
    text, auto, left = mechanical_merge(ours, base, theirs)
    assert (auto, left) == (2, 0) and "<<<<<<<" not in text
    assert text == "import a\nimport b\nimport c\n\nroutes = [\n    'home',\n    'billing',\n    'profile',\n]\n"

    # Same edit on both sides, formatted differently: mechanical.
    assert resolve_hunk(["x = 1\n"], ["x = 0\n"], ["x  = 1\n"]) is None  # different tokens: not the same change
    assert resolve_hunk(["x = 1\n"], ["x = 0\n"], ["  x = 1\n"]) == ["x = 1\n"]
    # Both sides change the same base line differently: needs judgement, keeps markers.
    text, auto, left = mechanical_merge("title v2\n", "title\n", "title - by Ben\n")
    assert (auto, left) == (0, 1)
    assert text == "<<<<<<< current\ntitle v2\n=======\ntitle - by Ben\n>>>>>>> this session\n"


def test_sync_resolves_mechanical_conflicts_without_the_agent(client, monkeypatch):  # noqa: F811
    ben, _jimmy, pid = _setup(client, "Rebase Mechanical", manual=True)
    sid = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(ben), json={}).json()["id"]
    rp, wt = _repo_path(pid), _wt(sid)
    readme = (rp / "README.md").read_text()
    _model(monkeypatch, [[{"type": "tool_use", "id": "tu_a", "name": "write_file",
                           "input": {"path": "README.md", "content": readme + "- Billing page\n"}}],
                         [{"type": "text", "text": "Added."}]])
    _say(client, ben, sid, "List the billing page in the README features.")

    # A teammate appends another line at the same place: a plain merge conflicts, but it is mechanical.
    (rp / "README.md").write_text(readme + "- Profile page\n")
    subprocess.run(["git", "commit", "-am", "List profile page"], cwd=rp, check=True, capture_output=True)
    calls = []
    monkeypatch.setattr(svc, "start_auto_turn", lambda *a: calls.append(a))
    r = client.post(f"/api/v1/sessions/{sid}/sync", headers=_auth(ben))
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert res["status"] == "rebased" and res["auto_resolved"] == 1, res
    text = (wt / "README.md").read_text()
    assert "<<<<<<<" not in text and text.endswith("- Profile page\n- Billing page\n")
    assert r.json()["session"]["redo"] is None and not calls  # no model call at all


def test_failed_resolve_falls_back_to_a_full_redo_on_main(client, monkeypatch):  # noqa: F811
    ben, _jimmy, pid = _setup(client, "Rebase Fallback", manual=True)
    sid = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(ben), json={}).json()["id"]
    rp, wt = _repo_path(pid), _wt(sid)
    title_line = (rp / "README.md").read_text().splitlines()[0]
    _model(monkeypatch, [_edit("README.md", title_line, title_line + " - by Ben"), [{"type": "text", "text": "Renamed."}]])
    _say(client, ben, sid, "Add the author name to the README title so readers know who maintains it.")
    (rp / "README.md").write_text((rp / "README.md").read_text().replace(title_line, title_line + " (v2)", 1))
    subprocess.run(["git", "commit", "-am", "Rename project to v2"], cwd=rp, check=True, capture_output=True)

    res = client.post(f"/api/v1/sessions/{sid}/sync", headers=_auth(ben)).json()["result"]
    assert res["status"] == "needs_agent" and res["mode"] == "resolve" and "Resolve ONLY those marked hunks" in res["prompt"]

    # The agent's resolve turn leaves the markers in: fall back to a full redo on a clean main.
    _model(monkeypatch, [[{"type": "text", "text": "I could not work it out."}]])
    ev = _say(client, ben, sid, res["prompt"])
    assert any(e["type"] == "status" and "redone from scratch" in e.get("text", "") for e in ev), ev
    view = client.get(f"/api/v1/sessions/{sid}", headers=_auth(ben)).json()
    assert view["redo"]["mode"] == "redo" and "from scratch" in view["redo"]["prompt"] and "+" + title_line + " - by Ben" in view["redo"]["prompt"]
    assert (wt / "README.md").read_text() == (rp / "README.md").read_text()  # clean, on the latest main
    assert view["files"] == []

    # The redo turn implements it again on top; the request is closed.
    _model(monkeypatch, [_edit("README.md", title_line + " (v2)", title_line + " (v2) - by Ben"), [{"type": "text", "text": "Redone."}]])
    _say(client, ben, sid, view["redo"]["prompt"])
    view = client.get(f"/api/v1/sessions/{sid}", headers=_auth(ben)).json()
    assert view["redo"] is None and "(v2) - by Ben" in (wt / "README.md").read_text()


def test_auto_merge_starts_the_resolve_turn_by_itself(client, monkeypatch):  # noqa: F811
    ben, _jimmy, pid = _setup(client, "Rebase Auto")
    sid = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(ben), json={}).json()["id"]
    rp = _repo_path(pid)
    title_line = (rp / "README.md").read_text().splitlines()[0]
    _model(monkeypatch, [_edit("README.md", title_line, title_line + " - by Ben"), [{"type": "text", "text": "Done."}]])
    monkeypatch.setattr(svc, "auto_ship", lambda db, s: None)  # keep the change in the session for this test
    _say(client, ben, sid, "Add the author name to the README title so readers know who maintains it.")
    (rp / "README.md").write_text((rp / "README.md").read_text().replace(title_line, title_line + " (v2)", 1))
    subprocess.run(["git", "commit", "-am", "Rename project to v2"], cwd=rp, check=True, capture_output=True)

    calls = []
    monkeypatch.setattr(svc, "start_auto_turn", lambda sid_, uid, text: calls.append(text))
    res = client.post(f"/api/v1/sessions/{sid}/sync", headers=_auth(ben)).json()["result"]
    assert res["status"] == "needs_agent" and res["auto_started"] is True
    assert calls == [res["prompt"]]


def test_hot_shared_files_are_not_counted_as_conflicts(client):  # noqa: F811
    from types import SimpleNamespace

    from app.services.footprint import compare, hot_files, is_candidate, sensitivity_profile, split_suggestion

    ben, _jimmy, pid = _setup(client, "Hot Files", manual=True)
    rp = _repo_path(pid)
    (rp / "app").mkdir(exist_ok=True)
    for i, feature in enumerate(["billing", "profile", "search", "export", "audit"]):
        (rp / "app" / f"{feature}.py").write_text(f"def {feature}():\n    return {i}\n")
        with (rp / "app" / "routes.py").open("a") as fh:
            fh.write(f"include('{feature}')\n")
        subprocess.run(["git", "add", "-A"], cwd=rp, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", f"Add {feature}"], cwd=rp, check=True, capture_output=True)

    db = SessionLocal()
    try:
        hot = hot_files(db, uuid.UUID(pid))
    finally:
        db.close()
    routes = next(h for h in hot if h["path"] == "app/routes.py")
    assert routes["merged"] == 5 and routes["kind"] == "registry" and "register itself" in routes["suggestion"]
    assert not any(h["path"] == "app/billing.py" for h in hot)
    view = client.get(f"/api/v1/projects/{pid}/hot-files", headers=_auth(ben)).json()
    assert any(h["path"] == "app/routes.py" for h in view["files"])

    fp = lambda *paths: SimpleNamespace(files=[{"path": p} for p in paths], symbols=[], apis=[], tables=[])  # noqa: E731
    overlap = compare(fp("app/routes.py", "app/billing.py"), fp("app/routes.py", "app/profile.py"), {"app/routes.py"})
    assert overlap["files"] == [] and overlap["hot_files"] == ["app/routes.py"]
    assert is_candidate(overlap, sensitivity_profile("strict")) == (False, "")
    assert split_suggestion("backend/app/core/config.py")[0] == "config"
