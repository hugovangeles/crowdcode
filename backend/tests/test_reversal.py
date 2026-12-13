"""Ping-pong (direction) conflicts: Ben makes the title bigger, Jimmy makes it smaller, Ben makes it bigger again.

None of these run at the same time, so git never conflicts. The first undo only notifies Ben and still ships; the
second undo on the same chain stops auto-merge and pulls everyone into one direction conflict, shown with its
history and the AI's options; the chain also shows up as a thrash hotspot."""

import uuid

from test_crowdcode_suite import _auth, client  # noqa: F401  (fixture re-export)
from test_session_rebase import _edit, _model, _repo_path, _say, _setup

from app.ai.providers import LLMResult
from app.core.database import SessionLocal
from app.models.agent_session import AgentSession, SessionMessage
from app.models.conflict import Conflict, ReversalEvent
from app.models.execution import ExecutionTask
from app.models.intent import Intent
from app.models.platform import Notification
from app.services import turn_check

OPTIONS = [
    {"option_key": "A", "title": "Keep it big", "description": "The title stays big everywhere.", "is_recommended": False},
    {"option_key": "B", "title": "Keep it small", "description": "The title stays small everywhere.", "is_recommended": False},
    {"option_key": "C", "title": "Responsive size", "description": "Big on laptops, smaller on large screens.",
     "is_recommended": True},
]


def _fake_detector(monkeypatch, calls):
    def fake_detect(new, existing, state, **kw):
        calls.append({"new": new, "existing": existing, "state": state})
        text = new["original_prompt"].lower()
        want = "bigger" if "smaller" in text else "smaller" if "bigger" in text else None
        hit = [e["id"] for e in existing if want and want in e["original_prompt"].lower()]
        data = {"relationship": "conflict" if hit else "compatible", "conflicting_intent_ids": hit, "confidence_score": 0.9,
                "topic": "README title size", "summary": "Bigger vs smaller title.", "severity": "High",
                "actual_disagreement": "One wants a bigger title, the other a smaller one.",
                "options": OPTIONS if "note" in state else []}
        return LLMResult(data=data, provider="openai", model="gpt-test")

    monkeypatch.setattr(turn_check, "effective_llm_choice", lambda db, pid: "openai:gpt-test")
    monkeypatch.setattr(turn_check, "detect_semantic_conflict", fake_detect)


def _tasks(pid):
    db = SessionLocal()
    try:
        return [(t.id, t.status) for t in db.query(ExecutionTask).filter(ExecutionTask.project_id == uuid.UUID(pid))
                .order_by(ExecutionTask.created_at).all()]
    finally:
        db.close()


def _intent_of(sid):
    db = SessionLocal()
    try:
        s = db.query(AgentSession).filter(AgentSession.id == uuid.UUID(sid)).one()
        return db.query(Intent).filter(Intent.id == s.intent_id).one()
    finally:
        db.close()


def _events(sid, kind):
    db = SessionLocal()
    try:
        rows = db.query(SessionMessage).filter(SessionMessage.session_id == uuid.UUID(sid), SessionMessage.role == "event").all()
        return [b for r in rows for b in r.blocks or [] if b.get("kind") == kind]
    finally:
        db.close()


def test_ping_pong_notifies_once_then_goes_to_the_team(client, monkeypatch):  # noqa: F811
    ben, jimmy, pid = _setup(client, "Ping Pong")
    rp = _repo_path(pid)
    title = (rp / "README.md").read_text().splitlines()[0]
    calls: list[dict] = []
    _fake_detector(monkeypatch, calls)

    # 1. Ben: bigger. Merges.
    sid_b = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(ben), json={}).json()["id"]
    _model(monkeypatch, [_edit("README.md", title, title.upper()), [{"type": "text", "text": "Bigger."}]])
    _say(client, ben, sid_b, "Make the README title bigger.")
    (t1, _), = _tasks(pid)
    assert client.post(f"/api/v1/execution-tasks/{t1}/run", headers=_auth(ben), json={}).json()["status"] == "Completed"

    # 2. Jimmy: smaller. First undo: no conflict, still ships, Ben is told why.
    sid_j = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(jimmy), json={}).json()["id"]
    _model(monkeypatch, [_edit("README.md", title.upper(), title.lower()), [{"type": "text", "text": "Smaller."}]])
    ev = _say(client, jimmy, sid_j, "Make the README title smaller.")
    assert not [e for e in ev if e["type"] == "event" and e["event"].get("kind") == "intent_conflict"]
    assert _intent_of(sid_j).status != "Conflict Detected"
    assert _events(sid_j, "reversal_notice") and _events(sid_b, "reversal_notice")
    db = SessionLocal()
    try:
        ben_id = _intent_of(sid_b).contributor_id
        n = db.query(Notification).filter(Notification.user_id == ben_id, Notification.project_id == uuid.UUID(pid),
                                         Notification.event_type == "intent.reversed").one()
        assert "undid your change" in n.title and "bigger title" in n.body
        assert db.query(Conflict).filter(Conflict.project_id == uuid.UUID(pid)).count() == 0
    finally:
        db.close()
    tasks = _tasks(pid)
    assert len(tasks) == 2
    assert client.post(f"/api/v1/execution-tasks/{tasks[1][0]}/run", headers=_auth(jimmy), json={}).json()["status"] == "Completed"
    assert (rp / "README.md").read_text().startswith(title.lower())

    # Saying it again in the same session is not a new step.
    _model(monkeypatch, [[{"type": "text", "text": "Already small."}]])
    _say(client, jimmy, sid_j, "Keep the README title smaller please.")
    db = SessionLocal()
    try:
        assert db.query(ReversalEvent).filter(ReversalEvent.project_id == uuid.UUID(pid)).count() == 1
    finally:
        db.close()

    # 3. Ben: bigger again. Second undo on the chain: the team decides; nothing ships meanwhile.
    _model(monkeypatch, [[{"type": "text", "text": "Waiting for the team."}]])
    ev = _say(client, ben, sid_b, "Make the README title bigger again.")
    alerts = [e["event"] for e in ev if e["type"] == "event" and e["event"].get("kind") == "intent_conflict"]
    assert alerts and alerts[0]["severity"] == "high" and "back and forth" in alerts[0]["detail"], alerts
    assert _intent_of(sid_b).status == "Conflict Detected"
    assert _intent_of(sid_j).status == "Completed"  # Jimmy's merge stands
    assert len(_tasks(pid)) == 2
    assert any("note" in c["state"] and "Make the README title bigger" in c["state"]["note"] for c in calls)

    db = SessionLocal()
    try:
        c = db.query(Conflict).filter(Conflict.project_id == uuid.UUID(pid)).one()
        cid = str(c.id)
    finally:
        db.close()
    detail = client.get(f"/api/v1/conflicts/{cid}", headers=_auth(jimmy)).json()
    assert detail["conflict_category"] == "Direction Conflict"
    assert [h["request"] for h in detail["reversal_history"]] == [
        "Make the README title bigger.", "Make the README title smaller.", "Make the README title bigger again."]
    assert {s["contributor"]["username"] for s in detail["sides"]} >= {"ben", "jimmy"} or len(detail["sides"]) >= 2
    prop = detail["proposals"][0]
    assert [o["option_key"] for o in prop["options"]] == ["A", "B", "C"] and prop["recommended_option_key"] == "C"

    hs = client.get(f"/api/v1/projects/{pid}/conflict-hotspots", headers=_auth(ben)).json()["hotspots"]
    assert hs[0]["flips"] == 2 and hs[0]["state"] == "in_conflicts" and hs[0]["conflict_id"] == cid
    assert len(hs[0]["people"]) == 2

    # Split votes decide nothing; changing a vote to match settles it.
    pr = f"/api/v1/proposals/{prop['id']}"
    r = client.post(f"{pr}/approve", headers=_auth(ben), json={"selected_option_key": "A"}).json()
    r = client.post(f"{pr}/approve", headers=_auth(jimmy), json={"selected_option_key": "C"}).json()
    assert r["proposal_status"] == "Awaiting Approval" and r["evaluation"]["split"] is True, r
    assert r["evaluation"]["votes_by_option"] == {"A": 1, "C": 1} and not r.get("decision")
    r = client.post(f"{pr}/approve", headers=_auth(ben), json={"selected_option_key": "C"}).json()
    assert r["evaluation"]["split"] is False and r["evaluation"]["agreed_option"] == "C", r
    if r["proposal_status"] == "Approved":
        assert r["decision"]
