import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_project_with_roles
from app.core.database import get_db
from app.models.consensus import Decision, ResolutionProposal
from app.models.execution import ExecutionTask, PullRequest
from app.models.identity import User
from app.services.audit import record_audit
from app.services.consensus import cast_proposal_vote
from app.services.project_state import record_state_transition

router = APIRouter(tags=["Decisions & Consensus"])


class ProposalVoteRequest(BaseModel):
    selected_option_key: str | None = None
    comment: str = ""


class SupersedeDecisionRequest(BaseModel):
    final_agreed_behavior: str = Field(min_length=5)
    reasons: str = Field(min_length=3)
    acceptance_criteria: list[str] = Field(default_factory=list)


def _serialize_decision(d: Decision) -> dict:
    return {
        "id": str(d.id),
        "project_id": str(d.project_id),
        "proposal_id": str(d.proposal_id) if d.proposal_id else None,
        "decision_code": d.decision_code,
        "conflict_ids": d.conflict_ids,
        "related_intent_ids": d.related_intent_ids,
        "final_agreed_behavior": d.final_agreed_behavior,
        "rejected_alternatives": d.rejected_alternatives,
        "reasons": d.reasons,
        "risks_accepted": d.risks_accepted,
        "approvers": d.approvers,
        "acceptance_criteria": d.acceptance_criteria,
        "project_state_version": d.project_state_version,
        "status": d.status,
        "version": d.version,
        "supersedes_decision_id": str(d.supersedes_decision_id) if d.supersedes_decision_id else None,
        "created_at": d.created_at.isoformat(),
    }


@router.post("/proposals/{proposal_id}/approve")
def approve_proposal(
    proposal_id: uuid.UUID,
    body: ProposalVoteRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    proposal = db.query(ResolutionProposal).filter(ResolutionProposal.id == proposal_id).first()
    if not proposal:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
    _, roles = get_project_with_roles(db, proposal.project_id, current_user)
    try:
        res = cast_proposal_vote(
            db,
            proposal=proposal,
            user=current_user,
            user_roles=roles,
            choice="approve",
            selected_option_key=body.selected_option_key,
            comment=body.comment,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    db.commit()
    return {
        "proposal_status": res["proposal_status"],
        "evaluation": res["evaluation"],
        "decision": _serialize_decision(res["decision"]) if res["decision"] else None,
    }


@router.post("/proposals/{proposal_id}/reject")
def reject_proposal(
    proposal_id: uuid.UUID,
    body: ProposalVoteRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    proposal = db.query(ResolutionProposal).filter(ResolutionProposal.id == proposal_id).first()
    if not proposal:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
    _, roles = get_project_with_roles(db, proposal.project_id, current_user)
    try:
        res = cast_proposal_vote(
            db,
            proposal=proposal,
            user=current_user,
            user_roles=roles,
            choice="reject",
            selected_option_key=body.selected_option_key,
            comment=body.comment,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))

    db.commit()
    return {"proposal_status": res["proposal_status"], "evaluation": res["evaluation"]}


@router.get("/projects/{project_id}/decisions")
def list_decisions(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(db, project_id, current_user)
    decisions = (
        db.query(Decision)
        .filter(Decision.project_id == project_id)
        .order_by(Decision.created_at.desc())
        .all()
    )
    return [_serialize_decision(d) for d in decisions]


@router.get("/decisions/{decision_id}")
def get_decision(
    decision_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    d = db.query(Decision).filter(Decision.id == decision_id).first()
    if not d:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Decision not found")
    get_project_with_roles(db, d.project_id, current_user)
    return _serialize_decision(d)


@router.post("/decisions/{decision_id}/supersede", status_code=status.HTTP_201_CREATED)
def supersede_decision(
    decision_id: uuid.UUID,
    body: SupersedeDecisionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    old = db.query(Decision).filter(Decision.id == decision_id).first()
    if not old:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Decision not found")
    _, roles = get_project_with_roles(
        db,
        old.project_id,
        current_user,
        required_roles={"project_admin", "product_owner"},
    )
    if old.status != "Approved":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Only an Approved decision can be superseded (current: {old.status})")
    old.status = "Superseded"
    # Work based on the old decision must not land: stop it and close its PRs (history is kept).
    for t in db.query(ExecutionTask).filter(
        ExecutionTask.decision_id == old.id, ExecutionTask.status.notin_(["Completed", "Merged", "Cancelled"])
    ):
        t.status = "Cancelled"
        t.current_stage = "decision_superseded"
        t.error_details = f"{old.decision_code} was superseded; enqueue the new decision instead."
        for pr in db.query(PullRequest).filter(PullRequest.task_id == t.id, PullRequest.status.in_(["Open", "Approved", "Conflict"])):
            pr.status = "Closed"
            pr.merge_gate_status = "blocked"
    new_dec = Decision(
        project_id=old.project_id,
        proposal_id=old.proposal_id,
        decision_code=f"{old.decision_code}-v{old.version + 1}",
        conflict_ids=old.conflict_ids,
        related_intent_ids=old.related_intent_ids,
        final_agreed_behavior=body.final_agreed_behavior,
        rejected_alternatives=old.rejected_alternatives,
        reasons=body.reasons,
        risks_accepted=old.risks_accepted,
        approvers=[{"user_id": str(current_user.id), "username": current_user.username, "role": ",".join(roles)}],
        acceptance_criteria=body.acceptance_criteria or old.acceptance_criteria,
        status="Approved",
        version=old.version + 1,
        supersedes_decision_id=old.id,
    )
    db.add(new_dec)
    db.flush()

    def _supersede_state(doc: dict) -> dict:
        decs = doc.setdefault("decisions", {})
        active = [x for x in decs.get("active", []) if x.get("decision_id") != str(old.id)]
        active.append({"decision_id": str(new_dec.id), "decision_code": new_dec.decision_code, "behavior": new_dec.final_agreed_behavior})
        decs["active"] = active
        decs.setdefault("superseded", []).append({"decision_id": str(old.id), "decision_code": old.decision_code})
        return doc

    sv = record_state_transition(
        db,
        project_id=old.project_id,
        state_layer="approved_target",
        mutator=_supersede_state,
        diff_summary=f"{new_dec.decision_code} supersedes {old.decision_code}",
        change_reason=body.reasons,
        actor_id=current_user.id,
        decision_id=new_dec.id,
    )
    new_dec.project_state_version = sv.version
    record_audit(
        db,
        action="decision.superseded",
        resource_type="decision",
        resource_id=new_dec.id,
        actor_id=current_user.id,
        project_id=old.project_id,
        details={"old_decision_id": str(old.id), "new_code": new_dec.decision_code},
    )
    db.commit()
    return _serialize_decision(new_dec)
