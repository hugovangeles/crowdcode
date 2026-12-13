"""Ping-pong (direction) conflicts: people taking turns undoing each other's merged changes.

A makes the font bigger and it merges; B makes it smaller and it merges; A makes it bigger again. No two changes ever
run at the same time, so neither git nor the concurrent-intent check sees a conflict, yet the two people want
different products. CrowdCode keeps a ledger of reversals of merged work:

* Step 1 (B undoes A): nothing is blocked. B's change ships as usual; A is told who undid it and why.
* Step 2 inside ``WINDOW`` (anyone undoes the undo, on the same chain): auto-merge stops for that change and a
  direction conflict is opened with *everyone* in the chain (often more than two people). The team picks an option
  in Conflicts; the resulting decision then guards future requests like any other decision.

The chain is what ties the steps together, so no attribute taxonomy is needed: a new request that contradicts a
change which itself was a reversal continues that chain.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.agent_session import AgentSession
from app.models.base import utcnow
from app.models.conflict import Conflict, ConflictAnalysis, ReversalEvent
from app.models.identity import User
from app.models.intent import Intent

WINDOW = timedelta(days=14)
ESCALATE_AT_STEP = 2
DIRECTION_CATEGORY = "Direction Conflict"


def _name(db: Session, user_id: uuid.UUID | None) -> str:
    u = db.query(User).filter(User.id == user_id).first() if user_id else None
    return (u.full_name or u.username) if u else "A teammate"


def _chain_for(db: Session, project_id: uuid.UUID, intent: Intent, reversed_ids: list[uuid.UUID]) -> list[ReversalEvent]:
    """Events (inside the window) this new reversal continues: a reversed change that was itself a reversal, or a
    change that undid this very intent."""
    since = utcnow() - WINDOW
    hit = (
        db.query(ReversalEvent)
        .filter(
            ReversalEvent.project_id == project_id,
            ReversalEvent.created_at >= since,
            (ReversalEvent.reverser_intent_id.in_(reversed_ids)) | (ReversalEvent.reversed_intent_id == intent.id),
        )
        .order_by(ReversalEvent.created_at.desc())
        .first()
    )
    if hit is None:
        return []
    return (
        db.query(ReversalEvent)
        .filter(ReversalEvent.chain_id == hit.chain_id)
        .order_by(ReversalEvent.step, ReversalEvent.created_at)
        .all()
    )


def _sessions_of(db: Session, intent_ids: set[uuid.UUID]) -> list[AgentSession]:
    if not intent_ids:
        return []
    return db.query(AgentSession).filter(AgentSession.intent_id.in_(list(intent_ids))).all()


def handle_merged_reversal(
    db: Session,
    *,
    session: AgentSession,
    intent: Intent,
    text: str,
    reversed_intents: list[Intent],
    data: dict[str, Any],
    detector_result: Any,
    redetect: Any = None,
) -> dict[str, Any] | None:
    """``text`` (the new request in ``session``) undoes ``reversed_intents``, which are all merged.

    Records the reversal. Returns None when it only notifies (step 1, or a repeat of a reversal already recorded),
    or the conflict hit (same shape as ``turn_check.check_turn``) when it escalates.
    ``redetect(existing, note)`` may re-run the conflict detector with the full history to get better options."""
    from app.services.claims import add_event
    from app.services.intent_engine import open_semantic_conflict
    from app.services.notifications import notify_project_members

    reversed_ids = [i.id for i in reversed_intents]
    # The same person pushing the same way again on the same change is not a new step.
    repeat = (db.query(ReversalEvent.id)
              .filter(ReversalEvent.reverser_intent_id == intent.id, ReversalEvent.reversed_intent_id.in_(reversed_ids),
                      ReversalEvent.created_at >= utcnow() - WINDOW).first())
    if repeat is not None:
        return None
    chain = _chain_for(db, intent.project_id, intent, reversed_ids)

    topic = (chain[0].topic if chain else "") or data.get("topic") or "Opposite change"
    reason = (data.get("actual_disagreement") or data.get("summary") or "").strip()
    chain_id = chain[0].chain_id if chain else uuid.uuid4()
    step = (max(e.step for e in chain) + 1) if chain else 1
    new_events = []
    for rev in reversed_intents:
        ev = ReversalEvent(
            project_id=intent.project_id, chain_id=chain_id, step=step, topic=topic[:300],
            reversed_intent_id=rev.id, reverser_intent_id=intent.id,
            reversed_user_id=rev.contributor_id, reverser_user_id=session.user_id,
            reversed_request=(rev.original_prompt or "")[:2000], reverser_request=text[:2000], reason=reason[:2000],
        )
        db.add(ev)
        new_events.append(ev)
    db.flush()
    me = _name(db, session.user_id)

    if step < ESCALATE_AT_STEP:
        owners = {r.contributor_id for r in reversed_intents if r.contributor_id != session.user_id}
        notify_project_members(
            db,
            project_id=intent.project_id,
            user_ids=list(owners),
            event_type="intent.reversed",
            title=f"{me} undid your change: {topic}"[:250],
            body=(f"\"{text[:160]}\"" + (f" Why: {reason[:200]}" if reason else "")
                  + " If it goes back and forth once more, the team decides in Conflicts."),
            resource_type="intent",
            resource_id=str(intent.id),
            dedup_prefix=f"reversal:{chain_id}:{step}:{intent.id}",
        )
        notice = {"type": "alert", "key": f"reversal:{chain_id}:{step}", "kind": "reversal_notice", "severity": "low",
                  "stage": "L1", "action": ""}
        add_event(db, session, {**notice,
                                "title": f"This undoes {', '.join(sorted({_name(db, r.contributor_id) for r in reversed_intents}))}'s merged change",
                                "detail": "It can still ship automatically, and they have been told why. "
                                          "If the change goes back and forth again, the team will decide in Conflicts."})
        for other in _sessions_of(db, set(reversed_ids)):
            if other.id != session.id:
                add_event(db, other, {**notice, "title": f"{me} undid your change: {topic}",
                                      "detail": (f"Why: {reason} " if reason else "")
                                      + "If you change it back, the team decides in Conflicts instead of going back and forth."})
        return None

    # Step 2+: stop going back and forth. Everyone in the chain is pulled into one direction conflict.
    involved: dict[uuid.UUID, Intent] = {}
    chain_intent_ids = {i for e in [*chain, *new_events] for i in (e.reversed_intent_id, e.reverser_intent_id) if i}
    for i in db.query(Intent).filter(Intent.id.in_(list(chain_intent_ids))).all():
        if i.id != intent.id and i.deleted_at is None:
            involved[i.id] = i
    history = reversal_history(db, chain_id)
    cdata = dict(data)
    res = detector_result
    if redetect is not None:
        note = ("These requests have undone each other repeatedly (oldest first): "
                + " -> ".join(f"{h['who']}: {h['request'][:120]}" for h in history)
                + ". Both sides were merged, so this is a disagreement about product direction, not a code conflict. "
                  "Look for the context that makes each side right (screen size, audience, page, use case) and propose "
                  "options that can satisfy several sides at once, as well as picking one side. Keep each option "
                  "description to one sentence that says what happens if the team picks it.")
        try:
            better = redetect(list(involved.values()), note)
        except Exception:  # noqa: BLE001 - the first detection is good enough to open the case
            better = None
        if better is not None and (better.data or {}).get("options"):
            cdata.update({k: v for k, v in better.data.items() if k not in {"relationship", "conflicting_intent_ids"}})
            res = better
    cdata["conflicting_intent_ids"] = [str(i) for i in involved]
    cdata["topic"] = topic
    cdata["conflict_category"] = DIRECTION_CATEGORY
    cdata["conflict_type"] = "direction"
    cdata["severity"] = cdata.get("severity") or "High"
    if not cdata.get("summary"):
        cdata["summary"] = f"{topic}: changed back and forth {step} times by {len({h['who'] for h in history})} people."

    keep = {i.id: i.status for i in involved.values() if i.status == "Completed"}
    conflict, _ = open_semantic_conflict(db, intent, cdata, res, True, max(float(cdata.get("confidence_score", 0.9)), 0.9))
    for i in involved.values():
        if i.id in keep:
            i.status = keep[i.id]  # a merged change stays merged; the decision says what happens next
    intent.status = "Conflict Detected"  # this change does not ship until the team decides
    conflict.conflict_category = DIRECTION_CATEGORY
    analysis = (db.query(ConflictAnalysis).filter(ConflictAnalysis.conflict_id == conflict.id)
                .order_by(ConflictAnalysis.created_at.desc()).first())
    if analysis is not None:
        analysis.conflict_type = "direction"
    db.query(ReversalEvent).filter(ReversalEvent.chain_id == chain_id).update(
        {ReversalEvent.conflict_id: conflict.id}, synchronize_session=False)
    db.flush()

    sessions = {s.intent_id: s for s in _sessions_of(db, set(involved))}
    return {
        "conflict_id": str(conflict.id), "conflict_code": conflict.conflict_code, "topic": conflict.topic,
        "blocking": True, "confidence": float(cdata.get("confidence_score", 0.9)),
        "summary": f"This has gone back and forth {step} times. " + (cdata.get("summary") or ""),
        "with": [{"contributor": _name(db, i.contributor_id), "status": "merged" if i.status == "Completed" else i.status,
                  "session_id": str(sessions[i.id].id)} for i in involved.values() if i.id in sessions],
        "reversal_step": step,
    }


def reversal_history(db: Session, chain_id: uuid.UUID) -> list[dict[str, Any]]:
    """Oldest first: the original change, then each undo. One entry per person-turn."""
    events = (db.query(ReversalEvent).filter(ReversalEvent.chain_id == chain_id)
              .order_by(ReversalEvent.step, ReversalEvent.created_at).all())
    if not events:
        return []
    out: list[dict[str, Any]] = []
    first = events[0]
    orig = db.query(Intent).filter(Intent.id == first.reversed_intent_id).first() if first.reversed_intent_id else None
    out.append({"step": 0, "who": _name(db, first.reversed_user_id), "user_id": str(first.reversed_user_id or ""),
                "request": first.reversed_request, "reason": "", "merged": True,
                "at": (orig.updated_at if orig is not None else first.created_at).isoformat()})
    seen: set[tuple[int, Any]] = set()
    for e in events:
        if (e.step, e.reverser_intent_id) in seen:
            continue
        seen.add((e.step, e.reverser_intent_id))
        out.append({"step": e.step, "who": _name(db, e.reverser_user_id), "user_id": str(e.reverser_user_id or ""),
                    "request": e.reverser_request, "reason": e.reason, "merged": e.conflict_id is None or e.step < ESCALATE_AT_STEP,
                    "at": e.created_at.isoformat()})
    return out


def history_for_conflict(db: Session, conflict_id: uuid.UUID) -> list[dict[str, Any]]:
    ev = db.query(ReversalEvent).filter(ReversalEvent.conflict_id == conflict_id).first()
    return reversal_history(db, ev.chain_id) if ev else []


def hotspots(db: Session, project_id: uuid.UUID, days: int = 30, limit: int = 20) -> list[dict[str, Any]]:
    """Thrash hotspots: things the team keeps changing back and forth, most flips first."""
    since = utcnow() - timedelta(days=days)
    rows = (
        db.query(ReversalEvent.chain_id, func.max(ReversalEvent.step), func.min(ReversalEvent.created_at),
                 func.max(ReversalEvent.created_at))
        .filter(ReversalEvent.project_id == project_id, ReversalEvent.created_at >= since)
        .group_by(ReversalEvent.chain_id)
        .all()
    )
    out = []
    for chain_id, flips, first_at, last_at in rows:
        history = reversal_history(db, chain_id)
        ev = (db.query(ReversalEvent).filter(ReversalEvent.chain_id == chain_id)
              .order_by(ReversalEvent.created_at.desc()).first())
        conflict = db.query(Conflict).filter(Conflict.id == ev.conflict_id).first() if ev and ev.conflict_id else None
        people = list(dict.fromkeys(h["who"] for h in history))
        out.append({
            "chain_id": str(chain_id), "topic": ev.topic if ev else "", "flips": int(flips or 0),
            "people": people, "first_at": first_at.isoformat() if first_at else None,
            "last_at": last_at.isoformat() if last_at else None,
            "state": ("decided" if conflict and conflict.status == "Resolved" else "in_conflicts" if conflict else "watching"),
            "conflict_id": str(conflict.id) if conflict else None,
            "conflict_code": conflict.conflict_code if conflict else None,
        })
    out.sort(key=lambda h: (h["flips"], h["last_at"] or ""), reverse=True)
    return out[:limit]
