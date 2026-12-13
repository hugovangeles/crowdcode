"""Tell every session involved in a conflict how it ended, and bring unmerged work in line with the outcome.

When the team decides a conflict (an approved decision) or closes it (dismissed / deferred), each agent session whose
intent was part of it gets:

* an ``alert`` event of kind ``conflict_outcome`` (shown in the session, and passed to the model as a
  ``[CrowdCode notice]`` on its next turn, so "what was decided?" gets the right answer);
* its intent unblocked (decided / dismissed) or kept on hold (deferred);
* when a decision lands and the session still has changes that are not in main, those changes are **not** shipped as
  they are: an in-flight hand-off is withdrawn and an automatic agent turn is asked to make the branch match the
  decision first (the same resolve/redo path that :mod:`app.services.session_rebase` uses). The normal auto-merge
  runs after that turn.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import logger
from app.models.agent_session import AgentSession
from app.models.conflict import Conflict, ConflictIntent
from app.models.consensus import Decision
from app.models.execution import ExecutionTask, PullRequest
from app.models.intent import Intent
from app.services.claims import add_event
from app.services.realtime import ws_manager

_DONE = {"Completed", "Merged", "Cancelled"}


def short_behavior(decision: Decision, limit: int = 240) -> str:
    text = " ".join((decision.final_agreed_behavior or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def decision_redo_prompt(decision: Decision) -> str:
    return (f"The team decided {decision.decision_code}: {short_behavior(decision, 600)} "
            "Make this branch match the decision: undo anything that contradicts it, keep the rest. "
            "If nothing is left to change, say so.")


def _has_merged_work(db: Session, intent: Intent) -> bool:
    tasks = db.query(ExecutionTask).filter(ExecutionTask.project_id == intent.project_id, ExecutionTask.status == "Completed").all()
    return any(str(intent.id) in [str(x) for x in (t.source_intent_ids or [])] for t in tasks)


def _withdraw_handoff(db: Session, session: AgentSession, conflict: Conflict) -> bool:
    """A hand-off still on its way to main: cancel its task and PR and give the session back its change."""
    from app.services.agent_session import _IN_FLIGHT

    if session.status != "handed_off":
        return False
    tasks = [t for t in db.query(ExecutionTask).filter(ExecutionTask.project_id == session.project_id, ExecutionTask.status.in_(_IN_FLIGHT)).all()
             if str(session.intent_id) in [str(x) for x in (t.source_intent_ids or [])]]
    for t in tasks:
        t.status, t.current_stage = "Cancelled", "conflict_decided"
        t.error_details = f"{conflict.conflict_code} was decided; the change is redone to match the decision first."
        for pr in db.query(PullRequest).filter(PullRequest.task_id == t.id, PullRequest.status.in_(["Open", "Approved", "Conflict"])):
            pr.status, pr.merge_gate_status = "Closed", "blocked"
    session.status = "active"
    session.handoff = {k: v for k, v in (session.handoff or {}).items() if k == "redo"}
    session.patch_text = ""
    return True


def _sessions_for(db: Session, conflict: Conflict) -> list[tuple[Intent, AgentSession]]:
    ids = [l.intent_id for l in db.query(ConflictIntent).filter(ConflictIntent.conflict_id == conflict.id).all()]
    if not ids:
        return []
    intents = {i.id: i for i in db.query(Intent).filter(Intent.id.in_(ids)).all()}
    rows = (db.query(AgentSession).filter(AgentSession.intent_id.in_(ids), AgentSession.status.in_(["active", "handed_off"]))
            .order_by(AgentSession.created_at).all())
    return [(intents[s.intent_id], s) for s in rows if s.intent_id in intents]


def announce_conflict_outcome(db: Session, conflict: Conflict, *, outcome: str, decision: Decision | None = None) -> list[dict[str, Any]]:
    """outcome: ``decided`` (with ``decision``), ``dismissed`` or ``deferred``. Returns what happened per session.
    Call before the commit; the automatic turns it schedules wait for the commit to see their request."""
    from app.services.agent_session import worktree_diff
    from app.services.session_rebase import schedule_auto_redo

    report: list[dict[str, Any]] = []
    redo_sessions: list[AgentSession] = []
    for intent, session in _sessions_for(db, conflict):
        pending = session.status == "handed_off" or bool(_safe_diff(worktree_diff, session))
        action = "notice"
        if outcome == "decided" and decision is not None:
            title = f"{conflict.conflict_code} decided: {decision.decision_code}"
            if pending:
                _withdraw_handoff(db, session, conflict)
                prompt = decision_redo_prompt(decision)
                session.handoff = {**(session.handoff or {}), "redo": {
                    "mode": "decision", "prompt": prompt, "files": [], "decision_id": str(decision.id),
                    "reason": f"{decision.decision_code} decided {conflict.conflict_code}",
                }}
                intent.status = "Approved"  # not blocked; the redo turn ships under the decision
                redo_sessions.append(session)
                action = "redo"
                then = "Your changes are not merged yet, so the agent first updates them to match this decision; then they merge as usual."
            else:
                if intent.status in {"Conflict Detected", "Approved"} and _has_merged_work(db, intent):
                    intent.status = "Completed"
                elif intent.status == "Conflict Detected":
                    intent.status = "Approved"
                then = "Follow it from now on; requests that go against it are held."
            detail = f"The team decided {decision.decision_code}: {short_behavior(decision)} {then}"
        elif outcome == "dismissed":
            title = f"{conflict.conflict_code} dismissed"
            if intent.status == "Conflict Detected":
                intent.status = "Completed" if _has_merged_work(db, intent) else "Ready"
            detail = "The team dismissed this conflict: nothing was decided against your request, so you can carry on."
        else:
            title = f"{conflict.conflict_code} deferred"
            detail = "The team put this conflict off for later. Changes it covers stay on hold until someone reopens it."
        add_event(db, session, {
            "type": "alert", "kind": "conflict_outcome", "severity": "medium", "stage": "L1",
            "key": f"outcome:{conflict.id}:v{conflict.version}", "title": title, "detail": detail,
            "conflict_id": str(conflict.id), "action": "conflict",
            **({"decision_code": decision.decision_code} if decision is not None else {}),
        })
        ws_manager.emit_sync(str(session.project_id), "session.alerts",
                             {"session_id": str(session.id), "user_id": str(session.user_id), "new": [f"outcome:{conflict.id}"], "count": 0})
        report.append({"session_id": str(session.id), "intent_id": str(intent.id), "action": action})
    db.flush()
    for session in redo_sessions:
        try:
            if not schedule_auto_redo(db, session):
                for r in report:
                    if r["session_id"] == str(session.id):
                        r["action"] = "redo_waiting"  # no model can run unattended: the person presses "Let the agent redo it"
        except Exception as exc:  # noqa: BLE001 - announcing must never fail the vote
            logger.warning("Could not start the decision redo turn", extra={"extra": {"session_id": str(session.id), "error": str(exc)[:300]}})
    return report


def _safe_diff(fn, session: AgentSession) -> list[dict[str, Any]]:
    try:
        return fn(session)
    except Exception:  # noqa: BLE001 - a missing worktree just means nothing unmerged
        return []


def supersede_older_decisions(db: Session, decision: Decision) -> list[Decision]:
    """An earlier team decision about the same requests no longer applies once a newer one is approved."""
    mine = {str(x) for x in (decision.related_intent_ids or [])}
    if not mine:
        return []
    out: list[Decision] = []
    for d in (db.query(Decision).filter(Decision.project_id == decision.project_id, Decision.status == "Approved",
                                        Decision.id != decision.id, Decision.proposal_id.isnot(None))
              .order_by(Decision.created_at).all()):
        theirs = {str(x) for x in (d.related_intent_ids or [])}
        if theirs and theirs <= mine:
            d.status = "Superseded"
            out.append(d)
    if out:
        decision.supersedes_decision_id = out[-1].id
    return out


def latest_decision_for_intent(db: Session, project_id: uuid.UUID, intent_id: uuid.UUID) -> Decision | None:
    """The newest approved decision that covers this intent (an older one may have been overruled)."""
    rows = (db.query(Decision).filter(Decision.project_id == project_id, Decision.status == "Approved")
            .order_by(Decision.created_at.desc()).all())
    return next((d for d in rows if str(intent_id) in [str(x) for x in (d.related_intent_ids or [])]), None)


# ---------------------------------------------------------------------------
# The current truth, stated to the model on every turn
# ---------------------------------------------------------------------------

_OPEN_DONE = {"Resolved", "Dismissed", "Deferred"}


def current_state_note(db: Session, session: AgentSession) -> str:
    """One notice with how things stand *now* for this session's request. Sent with every turn, because the
    conversation (and an engine's own memory of it) still holds older notices and rejected edits that said writes
    were blocked by a conflict: those are history once the conflict is settled."""
    if not session.intent_id:
        return ""
    intent = db.query(Intent).filter(Intent.id == session.intent_id).first()
    if intent is None:
        return ""
    conflicts = (db.query(Conflict).join(ConflictIntent, ConflictIntent.conflict_id == Conflict.id)
                 .filter(ConflictIntent.intent_id == intent.id).order_by(Conflict.detected_at.desc()).all())
    open_ = [c for c in conflicts if c.status not in _OPEN_DONE]
    decisions = (db.query(Decision).filter(Decision.project_id == session.project_id)
                 .order_by(Decision.created_at.desc()).all())
    mine = [d for d in decisions if str(intent.id) in [str(x) for x in (d.related_intent_ids or [])]]
    in_force = [d for d in mine if d.status == "Approved"]
    overruled = [d for d in mine if d.status == "Superseded"]
    lines = ["[CrowdCode status — current; this replaces anything said earlier in the conversation]"]
    blocked = intent.status == "Conflict Detected"
    if open_:
        lines.append("Open conflict on this request: " + "; ".join(f"{c.conflict_code} \"{c.topic or c.title}\" ({c.status})" for c in open_)
                     + (". Code writes are paused until the team decides it in Conflicts." if blocked else "."))
    elif blocked:
        lines.append("This request goes against a team decision, so its changes are held (not merged) until someone reopens the conflict.")
    else:
        lines.append("Open conflicts on this request: none. Writing code is allowed (Claim Guard still reports overlaps with "
                     "teammates' lines as they happen).")
    if in_force:
        lines.append("Team decision in force for this request (the newest wins; follow it and answer questions about it from here): "
                     + " | ".join(f"{d.decision_code}: {short_behavior(d, 300)}" for d in in_force[:1])
                     + ". Where this session's own request differs from it, the decision wins: do not carry out the parts "
                       "that contradict it, and say so if asked.")
    if overruled:
        lines.append("Overruled, no longer apply: " + ", ".join(f"{d.decision_code} ({short_behavior(d, 80)})" for d in overruled[:3]) + ".")
    settled = [c for c in conflicts if c.status in _OPEN_DONE]
    if settled and not open_:
        lines.append("Earlier notices, alerts or rejected edits in this conversation that said writes were blocked by "
                     + ", ".join(c.conflict_code for c in settled[:3]) + " are history: that conflict is settled.")
    lines.append(f"Request status: {intent.status}.")
    return "\n".join(lines)


def backfill_conflict_outcomes(db: Session) -> int:
    """Sessions whose conflicts were settled before outcomes were announced never heard how they ended: post the
    notice once (keyed like the live one, so it is never posted twice). No redo turns: that work already ran."""
    from app.models.agent_session import SessionMessage

    posted = 0
    for c in db.query(Conflict).filter(Conflict.status.in_(["Resolved", "Dismissed"])).all():
        key = f"outcome:{c.id}:v{c.version}"
        decision = None
        if c.status == "Resolved":
            decision = next((d for d in db.query(Decision).filter(Decision.project_id == c.project_id, Decision.status == "Approved").all()
                             if str(c.id) in [str(x) for x in (d.conflict_ids or [])]), None)
            if decision is None:
                continue  # overruled by a later decision: that one's notice tells the story
        for intent, session in _sessions_for(db, c):
            rows = db.query(SessionMessage).filter(SessionMessage.session_id == session.id, SessionMessage.role == "event").all()
            if any((b or {}).get("key") == key for r in rows for b in (r.blocks or [])):
                continue
            if decision is not None:
                title = f"{c.conflict_code} decided: {decision.decision_code}"
                detail = f"The team decided {decision.decision_code}: {short_behavior(decision)} Follow it from now on; requests that go against it are held."
            else:
                title = f"{c.conflict_code} dismissed"
                detail = "The team dismissed this conflict: nothing was decided against your request, so you can carry on."
            add_event(db, session, {"type": "alert", "kind": "conflict_outcome", "severity": "medium", "stage": "L1", "key": key,
                                    "title": title, "detail": detail, "conflict_id": str(c.id), "action": "conflict",
                                    **({"decision_code": decision.decision_code} if decision else {})})
            posted += 1
    db.flush()
    return posted


def run_backfill() -> None:
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        n = backfill_conflict_outcomes(db)
        db.commit()
        if n:
            logger.info("Posted earlier conflict outcomes to sessions", extra={"extra": {"count": n}})
    except Exception as exc:  # noqa: BLE001 - startup must not fail on this
        db.rollback()
        logger.warning("Conflict outcome backfill failed", extra={"extra": {"error": str(exc)[:300]}})
    finally:
        db.close()
