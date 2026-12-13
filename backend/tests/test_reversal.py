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


def _against_decided(text, e):
    """The fake detector's view of a team decision: does this request go the other way?"""
    d = e["original_prompt"].lower()
    side = "small" if "stays small" in d else "big" if "stays big" in d else None
    if side == "small":
        return "bigger" in text
    if side == "big":
        return "smaller" in text
    return "bigger" in text or "smaller" in text


def _fake_detector(monkeypatch, calls):
    def fake_detect(new, existing, state, **kw):
        calls.append({"new": new, "existing": existing, "state": state})
        text = new["original_prompt"].lower()
        want = "bigger" if "smaller" in text else "smaller" if "bigger" in text else None
        hit = [e["id"] for e in existing if (_against_decided(text, e) if e.get("status") == "decided"
                                             else want and want in e["original_prompt"].lower())]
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
    if r["proposal_status"] != "Approved":  # a product owner may still be needed
        r = client.post(f"{pr}/approve", headers=_auth(ben), json={"selected_option_key": "C"}).json()
    assert r["proposal_status"] == "Approved" and r["decision"], r
    assert client.get(f"/api/v1/conflicts/{cid}", headers=_auth(ben)).json()["status"] == "Resolved"

    # A question about the outcome changes nothing: no new conflict.
    _model(monkeypatch, [[{"type": "text", "text": "The team chose option C."}]])
    _say(client, jimmy, sid_j, "So was the README title bigger or smaller in the end?")
    db = SessionLocal()
    try:
        assert db.query(Conflict).filter(Conflict.project_id == uuid.UUID(pid)).count() == 1
    finally:
        db.close()
    # Going against the decision is held and points at it, instead of opening the same conflict again.
    _model(monkeypatch, [[{"type": "text", "text": "Held."}]])
    _say(client, jimmy, sid_j, "Make the README title smaller.")
    guard = _events(sid_j, "decision_guard")
    assert guard and r["decision"]["decision_code"] in guard[0]["title"] and "reopen" in guard[0]["detail"], guard
    assert _intent_of(sid_j).status == "Conflict Detected"
    db = SessionLocal()
    try:
        assert db.query(Conflict).filter(Conflict.project_id == uuid.UUID(pid)).count() == 1
    finally:
        db.close()

    # Reopen: the decision stops applying, votes start over, the room says who reopened it.
    rr = client.post(f"/api/v1/conflicts/{cid}/reopen", headers=_auth(jimmy), json={"reason": "Users still complain"})
    assert rr.status_code == 200, rr.text
    again = rr.json()
    assert again["status"] == "In Discussion" and again["proposals"][0]["status"] == "Awaiting Approval"
    assert again["proposals"][0]["approvals"] == []
    decisions = client.get(f"/api/v1/projects/{pid}/decisions", headers=_auth(ben)).json()
    assert any(d["decision_code"] == r["decision"]["decision_code"] and d["status"] == "Superseded" for d in decisions), decisions
    room = client.get(f"/api/v1/discussions/{again['room_id']}", headers=_auth(ben)).json()
    assert "reopened this conflict: Users still complain" in room["messages"][-1]["content"]
    assert client.post(f"/api/v1/conflicts/{cid}/reopen", headers=_auth(jimmy), json={}).status_code == 400


def test_decision_reaches_sessions_and_unmerged_work_is_redone(client, monkeypatch):  # noqa: F811
    """Ben's bigger title is not merged yet when Jimmy asks for smaller; the team decides "keep it small". Both
    sessions learn the outcome, and Ben's unmerged change is not merged as it is: the agent is asked to redo it."""
    from app.models.consensus import Decision
    from app.services import agent_session as svc

    ben, jimmy, pid = _setup(client, "Outcome Demo")
    rp = _repo_path(pid)
    title = (rp / "README.md").read_text().splitlines()[0]

    def fake_detect(new, existing, state, **kw):
        text = new["original_prompt"].lower()
        hit = [e["id"] for e in existing if (_against_decided(text, e) if e.get("status") == "decided"
                                             else "smaller" in text and "bigger" in e["original_prompt"].lower())]
        data = {"relationship": "conflict" if hit else "compatible", "conflicting_intent_ids": hit, "confidence_score": 0.95,
                "topic": "README title size", "summary": "Bigger vs smaller title.", "severity": "High",
                "actual_disagreement": "One wants a bigger title, the other a smaller one.", "options": OPTIONS}
        return LLMResult(data=data, provider="openai", model="gpt-test")

    monkeypatch.setattr(turn_check, "effective_llm_choice", lambda db, pid: "openai:gpt-test")
    monkeypatch.setattr(turn_check, "detect_semantic_conflict", fake_detect)
    started: list[tuple[str, str]] = []
    monkeypatch.setattr(svc, "start_auto_turn", lambda sid, uid, text: started.append((str(sid), text)))

    # Ben: bigger. Auto-merge hands it off, but the task has not run: it is not in main yet.
    sid_b = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(ben), json={}).json()["id"]
    _model(monkeypatch, [_edit("README.md", title, title.upper()), [{"type": "text", "text": "Bigger."}]])
    _say(client, ben, sid_b, "Make the README title bigger.")
    (t1, st1), = _tasks(pid)
    assert st1 == "Queued"

    # Jimmy: smaller -> a conflict with Ben's unmerged change.
    sid_j = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(jimmy), json={}).json()["id"]
    _model(monkeypatch, [[{"type": "text", "text": "Waiting for the team."}]])
    _say(client, jimmy, sid_j, "Make the README title smaller.")
    db = SessionLocal()
    try:
        c = db.query(Conflict).filter(Conflict.project_id == uuid.UUID(pid)).one()
        cid = str(c.id)
    finally:
        db.close()
    detail = client.get(f"/api/v1/conflicts/{cid}", headers=_auth(ben)).json()
    sides = {s.get("intent_id") or s.get("id") for s in detail.get("sides", [])}
    prop = detail["proposals"][0]

    # The team decides B (keep it small).
    pr = f"/api/v1/proposals/{prop['id']}"
    r = client.post(f"{pr}/approve", headers=_auth(jimmy), json={"selected_option_key": "B"}).json()
    r = client.post(f"{pr}/approve", headers=_auth(ben), json={"selected_option_key": "B"}).json()
    assert r["proposal_status"] == "Approved" and r["decision"], r
    code = r["decision"]["decision_code"]

    # Every session involved is told, in the transcript and in what the model reads next.
    for sid in (sid_b, sid_j):
        out = _events(sid, "conflict_outcome")
        assert out and code in out[0]["title"] and "keep it small" in out[0]["detail"].lower(), (sid, out)
        db = SessionLocal()
        try:
            s = db.query(AgentSession).filter(AgentSession.id == uuid.UUID(sid)).one()
            svc.add_message(db, s, "user", [{"type": "text", "text": "So what was decided?"}])  # the next turn reads it
            history = svc.build_history(db, s, "offline")
            db.rollback()
            notices = [b["text"] for m in history if m["role"] == "user" for b in m["content"] if b.get("type") == "text"]
            assert any("[CrowdCode notice]" in t and code in t for t in notices), notices
            assert code in svc._system_prompt(db, s, None)
        finally:
            db.close()

    # Ben's unmerged change is not merged as it is: the hand-off is withdrawn and the agent is asked to redo it.
    assert dict(_tasks(pid))[t1] == "Cancelled"
    assert (rp / "README.md").read_text().startswith(title + "\n") or (rp / "README.md").read_text().splitlines()[0] == title
    db = SessionLocal()
    try:
        sb = db.query(AgentSession).filter(AgentSession.id == uuid.UUID(sid_b)).one()
        assert sb.status == "active"
        redo = (sb.handoff or {}).get("redo") or {}
        assert redo.get("mode") == "decision" and code in redo["prompt"] and "undo anything that contradicts" in redo["prompt"]
        assert started == [(sid_b, redo["prompt"])]
        assert _intent_of(sid_b).status != "Conflict Detected"
        assert _intent_of(sid_j).status != "Conflict Detected"
        assert db.query(Decision).filter(Decision.decision_code == code, Decision.project_id == uuid.UUID(pid)).one().status == "Approved"
    finally:
        db.close()

    # A question meanwhile does not count as having aligned the branch, and nothing ships.
    _model(monkeypatch, [[{"type": "text", "text": f"The team decided {code}."}]])
    _say(client, ben, sid_b, "So what was decided in the end?")
    assert len(_tasks(pid)) == 1
    db = SessionLocal()
    try:
        assert ((db.query(AgentSession).filter(AgentSession.id == uuid.UUID(sid_b)).one().handoff or {}).get("redo") or {}).get("mode") == "decision"
    finally:
        db.close()

    # The redo turn brings the branch in line; then it ships under the decision as usual.
    _model(monkeypatch, [_edit("README.md", title.upper(), title.lower()), [{"type": "text", "text": "Matched the decision."}]])
    _say(client, ben, sid_b, redo["prompt"])
    tasks = _tasks(pid)
    assert len(tasks) == 2 and tasks[1][1] == "Queued", tasks
    db = SessionLocal()
    try:
        t2 = db.query(ExecutionTask).filter(ExecutionTask.id == tasks[1][0]).one()
        assert db.query(Decision).filter(Decision.id == t2.decision_id).one().decision_code == code
    finally:
        db.close()
    assert sides is not None

    # Following the decision is not "going against it", even though it still contradicts Ben's overruled request.
    _model(monkeypatch, [[{"type": "text", "text": "Done."}]])
    _say(client, jimmy, sid_j, "Make the README title smaller, as the team decided.")
    assert not _events(sid_j, "decision_guard")
    # A follow-up fix after the decision already merged gets its own run instead of being folded into the old one.
    db = SessionLocal()
    try:
        t2 = db.query(ExecutionTask).filter(ExecutionTask.id == tasks[1][0]).one()
        t2.status = "Completed"
        sb = db.query(AgentSession).filter(AgentSession.id == uuid.UUID(sid_b)).one()
        sb.status, sb.handoff = "active", {}
        db.commit()
    finally:
        db.close()
    _model(monkeypatch, [_edit("README.md", title.lower(), title.lower() + "!"), [{"type": "text", "text": "Fixed."}]])
    _say(client, ben, sid_b, "Fix the punctuation in the README title.")
    res = client.post(f"/api/v1/sessions/{sid_b}/handoff", headers=_auth(ben))
    assert res.status_code == 200, res.text
    out = res.json()["result"]
    assert out["decision_code"] == code and out["task_id"] not in {str(t) for t, _ in tasks}, out
    assert len(_tasks(pid)) == 3
    assert _intent_of(sid_j).status != "Conflict Detected"
    db = SessionLocal()
    try:
        assert db.query(Conflict).filter(Conflict.project_id == uuid.UUID(pid)).count() == 1
    finally:
        db.close()


def test_settled_conflicts_reach_old_sessions_and_every_turn_states_the_truth(client, monkeypatch):  # noqa: F811
    """Sessions settled before outcomes were announced hear them once (backfill), and every turn's context says there
    is no open conflict any more, which decision is in force and which one was overruled."""
    from app.models.consensus import Decision
    from app.services import agent_session as svc
    from app.services.conflict_outcome import backfill_conflict_outcomes, current_state_note

    ben, jimmy, pid = _setup(client, "Backfill Demo")
    calls: list[dict] = []
    _fake_detector(monkeypatch, calls)
    _model(monkeypatch, [[{"type": "text", "text": "ok"}]])
    sid_b = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(ben), json={}).json()["id"]
    _say(client, ben, sid_b, "Make the README title bigger.")
    sid_j = client.post(f"/api/v1/projects/{pid}/sessions", headers=_auth(jimmy), json={}).json()["id"]
    _model(monkeypatch, [[{"type": "text", "text": "ok"}]])
    _say(client, jimmy, sid_j, "Make the README title smaller.")
    db = SessionLocal()
    try:
        c = db.query(Conflict).filter(Conflict.project_id == uuid.UUID(pid)).one()
        ib, ij = _intent_of(sid_b).id, _intent_of(sid_j).id
        # Settled the old way: resolved with two decisions, the older one never marked as overruled, no notices sent.
        c.status = "Resolved"
        old = Decision(project_id=c.project_id, decision_code="DEC-101", conflict_ids=[str(c.id)], related_intent_ids=[str(ib), str(ij)],
                       final_agreed_behavior="Keep the title small.", rejected_alternatives=[], reasons="", risks_accepted=[],
                       approvers=[], acceptance_criteria=[], project_state_version=1, status="Superseded", version=1)
        new = Decision(project_id=c.project_id, decision_code="DEC-102", conflict_ids=[str(c.id)], related_intent_ids=[str(ib), str(ij)],
                       final_agreed_behavior="Make the title big.", rejected_alternatives=[], reasons="", risks_accepted=[],
                       approvers=[], acceptance_criteria=[], project_state_version=1, status="Approved", version=1)
        db.add_all([old, new])
        for i in db.query(Intent).filter(Intent.id.in_([ib, ij])):
            i.status = "Completed"
        db.commit()

        assert backfill_conflict_outcomes(db) == 2
        db.commit()
        assert backfill_conflict_outcomes(db) == 0  # once only
        for sid in (sid_b, sid_j):
            out = _events(sid, "conflict_outcome")
            assert len(out) == 1 and "DEC-102" in out[0]["title"], out
            s = db.query(AgentSession).filter(AgentSession.id == uuid.UUID(sid)).one()
            note = current_state_note(db, s)
            assert "Open conflicts on this request: none" in note and "DEC-102" in note and "Make the title big" in note
            assert "Overruled" in note and "DEC-101" in note and "are history" in note
            # opencode keeps its own conversation: it gets the new notice and the current truth with the next message.
            nxt = svc._next_seq(db, s.id)
            pre = svc.engine_preamble(db, s, nxt)
            assert "[CrowdCode notice]" in pre and "DEC-102" in pre and "Open conflicts on this request: none" in pre
            # The built-in runtime gets the current truth at the end of the context, after any old notices.
            svc.add_message(db, s, "user", [{"type": "text", "text": "So what was decided?"}])
            last = svc.build_history(db, s, "offline")[-1]["content"][-1]["text"]
            assert last.startswith("[CrowdCode status") and "DEC-102" in last
            db.rollback()
    finally:
        db.close()
