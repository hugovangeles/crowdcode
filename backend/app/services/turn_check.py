"""L1 on every session turn: does this request contradict what a teammate asked for in their session?

An agent session has one intent (its first message), but people keep steering it: "make the title bigger" may be the
fifth message of a session about something else, and it may already be merged. So each new request is compared with
teammates' recent session requests (live or merged in the last week). A real contradiction (bigger vs smaller on the
same title) against work that is still in progress opens a conflict case like any L1 conflict. Undoing a teammate's
*merged* change goes through ``services/reversal.py``: the first undo only notifies them, and when it goes back and
forth again the team decides in Conflicts (nothing is merged automatically until then).
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.agent_platform.registry import effective_llm_choice, resolve_agent
from app.ai.orchestrator import detect_semantic_conflict
from app.ai.providers import call_structured
from app.models.agent_session import AgentSession, SessionMessage
from app.models.base import utcnow
from app.models.identity import ProjectSettings, User
from app.models.intent import Intent
from app.models.platform import IntegrationConfig
from app.services.ai_usage import record_ai_usage
from app.services.footprint import sensitivity_profile

log = logging.getLogger(__name__)
WINDOW = timedelta(days=7)
PER_SESSION = 6
MAX_SESSIONS = 12


def _requests(db: Session, session: AgentSession, since) -> list[str]:
    rows = (
        db.query(SessionMessage)
        .filter(SessionMessage.session_id == session.id, SessionMessage.role == "user", SessionMessage.created_at >= since)
        .order_by(SessionMessage.seq.desc())
        .limit(40)
        .all()
    )
    out: list[str] = []
    for r in rows:
        if not (r.meta or {}).get("user_id"):
            continue  # tool results, notices
        text = " ".join(b.get("text", "") for b in r.blocks or [] if b.get("type") == "text" and not b.get("_attachment")).strip()
        if text and not text.startswith("[CrowdCode notice]"):
            out.append(text[:500])
        if len(out) >= PER_SESSION:
            break
    return list(reversed(out))


def teammates_requests(db: Session, session: AgentSession) -> list[dict[str, Any]]:
    since = utcnow() - WINDOW
    others = (
        db.query(AgentSession)
        .filter(AgentSession.project_id == session.project_id, AgentSession.user_id != session.user_id,
                AgentSession.intent_id.isnot(None), AgentSession.last_activity_at >= since)
        .order_by(AgentSession.last_activity_at.desc())
        .limit(MAX_SESSIONS)
        .all()
    )
    out = []
    for o in others:
        reqs = _requests(db, o, since)
        intent = db.query(Intent).filter(Intent.id == o.intent_id).first()
        if not reqs or intent is None or intent.deleted_at is not None:
            continue
        owner = db.query(User).filter(User.id == o.user_id).first()
        out.append({
            "id": str(intent.id),
            "title": o.title,
            "original_prompt": "Requests made in this session, oldest first:\n" + "\n".join(f"- {r}" for r in reqs),
            "status": "merged" if intent.status == "Completed" else intent.status,
            "contributor_id": str(o.user_id),
            "contributor": (owner.full_name or owner.username) if owner else "",
            "_session_id": str(o.id),
        })
    return out


_ASK = re.compile(r"[?？]\s*$|嗎|呢|什麼|甚麼|為什麼|為何|怎麼|如何|到底|是不是|有沒有|多少|哪(個|裡|一)|\S還是\S|"
                  r"^\s*(what|why|how|which|who|when|where|is|are|was|were|did|does|do|can|could|should)\b", re.I)
_CHANGE = re.compile(r"^\s*(請|幫|把|改|將|讓|加|刪|移除|換|調|設|做|新增)|^\s*(please\s+)?(make|change|add|remove|delete|"
                     r"set|use|put|move|rename|fix|update|replace|increase|decrease|enlarge|shrink)\b", re.I)


def is_question(text: str) -> bool:
    """A question ("so was it bigger or smaller in the end?") asks for information and changes nothing, so it can
    never conflict with anyone. Requests phrased as questions ("can you make it bigger?") still count as changes."""
    t = (text or "").strip()
    if not t or _CHANGE.search(t):
        return False
    if re.search(r"^\s*(can|could|would|will)\s+you\b|^\s*(可以|能不能|能否)", t, re.I) and re.search(
            r"make|change|add|remove|set|改|加|刪|換|調|放大|縮小|變大|變小", t, re.I):
        return False
    return bool(_ASK.search(t))


def _decided_conflict(db: Session, intent_ids: list[uuid.UUID]) -> tuple[Any, Any] | None:
    """A resolved conflict (with its approved decision) that already settled one of these intents."""
    from app.models.conflict import Conflict, ConflictIntent
    from app.models.consensus import Decision

    rows = (db.query(Conflict).join(ConflictIntent, ConflictIntent.conflict_id == Conflict.id)
            .filter(ConflictIntent.intent_id.in_(intent_ids), Conflict.status == "Resolved")
            .order_by(Conflict.resolved_at.desc()).all())
    for c in rows:
        for d in db.query(Decision).filter(Decision.project_id == c.project_id, Decision.status == "Approved").all():
            if str(c.id) in [str(x) for x in (d.conflict_ids or [])]:
                return c, d
    return None


class _DecisionVerdict(BaseModel):
    end_result: str = ""
    goes_against_decision: bool
    reason: str = ""


_VERDICT_PROMPT = (
    "A software team settled a disagreement with a decision. A teammate now sends a new request to their coding agent. "
    "Imagine the request carried out and judge the END RESULT, not the words it uses: does the result end up the "
    "opposite of what the decision says? Removing or undoing something the rejected option added moves the result "
    "toward the decision, so it does not go against it. Carrying out the decision, or work the decision says nothing "
    "about, does not go against it either. "
    "Reply as JSON: {\"end_result\": \"what the result looks like, one sentence\", "
    "\"goes_against_decision\": true|false, \"reason\": \"one short sentence\"}."
)


def _against_decision(db: Session, session: AgentSession, new_payload: dict[str, Any], decision: Any, preferred: Any,
                      configs: list, rt: Any, intent: Intent) -> bool:
    """Does this request contradict the decision itself (not just the request the decision overruled)?

    The general conflict detector sees "bigger" next to a teammate's "smaller" and calls it a conflict even when the
    team decided "bigger"; so ask the narrow question directly, and use the detector only when no model answers."""
    behavior = (decision.final_agreed_behavior or "").strip()
    if not behavior:
        return True
    payload = {"decision": f"{decision.decision_code}: {behavior}",
               "rejected_alternatives": decision.rejected_alternatives or [],
               "requester_session_started_with": (intent.original_prompt or "")[:500],
               "new_request": new_payload.get("original_prompt", "")}
    # Small models misread "delete the line that made it smaller" as "make it smaller"; a majority of three
    # independent reads holds work back only when the request really goes the other way.
    votes: list[bool] = []
    for _ in range(3):
        res, _ = call_structured(preferred, _VERDICT_PROMPT, payload, _DecisionVerdict, configs)
        if res is None:
            break
        record_ai_usage(db, project_id=session.project_id, agent_role="ConflictDetector", result=res,
                        requested_provider=rt.requested, resource_type="intent", resource_id=intent.id)
        votes.append(bool(res.data.get("goes_against_decision")))
        log.info("decision check %s vs %s: %s (%s)", intent.id, decision.decision_code,
                 "against" if votes[-1] else "aligned", res.data.get("reason", ""))
        if votes.count(True) >= 2 or votes.count(False) >= 2:
            return votes.count(True) >= 2
    if votes:
        return votes.count(True) > votes.count(False)
    pseudo = {"id": str(decision.id), "title": f"Team decision {decision.decision_code}",
              "original_prompt": f"The team decided: {behavior}", "status": "decided"}
    det = detect_semantic_conflict(new_payload, [pseudo],
                                   {"note": "Does the new request contradict this team decision? Doing what the decision "
                                            "says, or something it does not rule out, is not a conflict."},
                                   preferred_provider=preferred, integration_configs=configs, runtime=rt)
    record_ai_usage(db, project_id=session.project_id, agent_role="ConflictDetector", result=det,
                    requested_provider=rt.requested, resource_type="intent", resource_id=intent.id)
    return det.data.get("relationship") == "conflict"


def check_turn(db: Session, session: AgentSession, text: str) -> dict[str, Any] | None:
    """Returns the conflict that was opened (or joined), or None."""
    from app.services.intent_engine import open_semantic_conflict

    if not session.intent_id or len(text.strip()) < 2 or is_question(text):
        return None  # questions change nothing, so they never open conflicts
    preferred = effective_llm_choice(db, session.project_id)
    if preferred == "local_dev":
        return None  # the offline matcher cannot judge "bigger vs smaller" reliably; L2/L3 still run
    intent = db.query(Intent).filter(Intent.id == session.intent_id).first()
    if intent is None or intent.status == "Conflict Detected":
        return None
    existing = teammates_requests(db, session)
    if not existing:
        return None
    configs = db.query(IntegrationConfig).filter(IntegrationConfig.project_id == session.project_id).all()
    rt = resolve_agent(db, session.project_id, "conflict-detector", intent_id=intent.id)
    new_payload = {"id": str(intent.id), "title": session.title, "original_prompt": text,
                   "affected_modules": intent.affected_modules, "confidence_score": 0.9}
    res = detect_semantic_conflict(new_payload, [{k: v for k, v in e.items() if not k.startswith("_")} for e in existing],
                                   {"note": "Compare the new request with each teammate's session requests."},
                                   preferred_provider=preferred, integration_configs=configs, runtime=rt)
    record_ai_usage(db, project_id=session.project_id, agent_role="ConflictDetector", result=res,
                    requested_provider=rt.requested, resource_type="intent", resource_id=intent.id)
    data = res.data
    if data.get("relationship") != "conflict" or not data.get("conflicting_intent_ids"):
        return None
    # Already decided by the team: point at the decision instead of opening the same conflict again.
    named_ids = [uuid.UUID(x) for x in data["conflicting_intent_ids"]]
    settled = _decided_conflict(db, [*named_ids, intent.id])
    if settled is not None:
        from app.services.claims import add_event

        from app.models.conflict import ConflictIntent

        conflict, decision = settled
        # The teammate's request clashes with this one, but the team already chose a side. Implementing the decision
        # (or anything it allows) is fine even when it contradicts the overruled request; only going against the
        # decision itself is held.
        if not _against_decision(db, session, new_payload, decision, preferred, configs, rt, intent):
            return None
        # It goes against what the team decided: hold it (no new conflict, no auto-merge) until someone reopens it.
        if not db.query(ConflictIntent).filter(ConflictIntent.conflict_id == conflict.id, ConflictIntent.intent_id == intent.id).first():
            db.add(ConflictIntent(conflict_id=conflict.id, intent_id=intent.id))
        intent.status = "Conflict Detected"
        add_event(db, session, {
            "type": "alert", "key": f"decided:{decision.id}:{intent.id}", "kind": "decision_guard", "severity": "high", "stage": "L0",
            "title": f"Already decided in {decision.decision_code}",
            "detail": f"{(decision.final_agreed_behavior or '').strip()[:300]} This change goes against it, so it will not be "
                      f"merged. To change the decision, reopen {conflict.conflict_code}.",
            "conflict_id": str(conflict.id), "action": "conflict",
        })
        return None
    ps = db.query(ProjectSettings).filter(ProjectSettings.project_id == session.project_id).first()
    confidence = float(data.get("confidence_score", 0.9))
    blocking = confidence >= sensitivity_profile(ps.conflict_sensitivity if ps else "balanced")["semantic_block"]
    named = db.query(Intent).filter(Intent.id.in_([uuid.UUID(x) for x in data["conflicting_intent_ids"]])).all()
    named = [i for i in named if i.id != intent.id and i.deleted_at is None]
    if blocking and named and all(i.status == "Completed" for i in named):
        # Undoing a teammate's merged change: notify the first time, let the team decide when it ping-pongs.
        from app.services.reversal import handle_merged_reversal

        by_id = {e["id"]: {k: v for k, v in e.items() if not k.startswith("_")} for e in existing}

        def redetect(intents: list[Intent], note: str):
            others = [by_id.get(str(i.id)) or {"id": str(i.id), "title": i.title, "original_prompt": i.original_prompt,
                                                "status": "merged" if i.status == "Completed" else i.status}
                      for i in intents]
            r = detect_semantic_conflict(new_payload, others, {"note": note}, preferred_provider=preferred,
                                         integration_configs=configs, runtime=rt)
            record_ai_usage(db, project_id=session.project_id, agent_role="ConflictDetector", result=r,
                            requested_provider=rt.requested, resource_type="intent", resource_id=intent.id)
            return r

        return handle_merged_reversal(db, session=session, intent=intent, text=text, reversed_intents=named,
                                      data=data, detector_result=res, redetect=redetect)
    # A merged change stays merged (Completed); the conflict decides what happens next.
    keep = {i.id: i.status for i in db.query(Intent).filter(
        Intent.id.in_([uuid.UUID(x) for x in data["conflicting_intent_ids"]])).all() if i.status == "Completed"}
    conflict, _ = open_semantic_conflict(db, intent, data, res, blocking, confidence)
    for i in db.query(Intent).filter(Intent.id.in_(list(keep))).all():
        i.status = keep[i.id]
    if not blocking:
        intent.status = intent.status if intent.status != "Conflict Detected" else "Ready"
    others = [e for e in existing if e["id"] in set(data["conflicting_intent_ids"])]
    return {
        "conflict_id": str(conflict.id), "conflict_code": conflict.conflict_code, "topic": conflict.topic,
        "blocking": blocking, "confidence": confidence, "summary": data.get("summary") or data.get("actual_disagreement") or "",
        "with": [{"contributor": e["contributor"], "status": e["status"], "session_id": e["_session_id"]} for e in others],
    }
