import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.orchestrator import detect_semantic_conflict
from app.api.deps import get_current_user, get_project_with_roles
from app.core.database import get_db
from app.models.conflict import Conflict, ConflictAnalysis, ConflictIntent, DiscussionRoom
from app.models.consensus import DecisionApproval, ProposalOption, ResolutionProposal
from app.models.identity import User
from app.models.intent import Intent
from app.services.project_state import get_or_create_project_state
from app.services.reversal import history_for_conflict, hotspots

router = APIRouter(tags=["Conflicts"])


class ProposalCreateRequest(BaseModel):
    title: str = Field(min_length=3)
    problem_summary: str = Field(min_length=5)
    recommended_option_key: str = "A"
    reasoning: str = ""
    options: list[dict] = Field(min_length=2)


def _serialize_conflict(db: Session, c: Conflict) -> dict:
    intent_links = db.query(ConflictIntent).filter(ConflictIntent.conflict_id == c.id).all()
    intents = db.query(Intent).filter(Intent.id.in_([l.intent_id for l in intent_links])).all()
    sides = []
    for inv in intents:
        u = db.query(User).filter(User.id == inv.contributor_id).first()
        sides.append(
            {
                "intent_id": str(inv.id),
                "title": inv.title,
                "original_prompt": inv.original_prompt,
                "priority": inv.priority,
                "status": inv.status,
                "contributor": {
                    "id": str(u.id),
                    "username": u.username,
                    "full_name": u.full_name,
                    "avatar_color": u.avatar_color,
                }
                if u
                else None,
            }
        )
    latest_analysis = (
        db.query(ConflictAnalysis)
        .filter(ConflictAnalysis.conflict_id == c.id)
        .order_by(ConflictAnalysis.created_at.desc())
        .first()
    )
    room = db.query(DiscussionRoom).filter(DiscussionRoom.conflict_id == c.id).first()
    proposals = (
        db.query(ResolutionProposal)
        .filter(ResolutionProposal.conflict_id == c.id)
        .order_by(ResolutionProposal.version.desc())
        .all()
    )
    serialized_proposals = []
    for p in proposals:
        opts = db.query(ProposalOption).filter(ProposalOption.proposal_id == p.id).order_by(ProposalOption.option_key).all()
        approvals = (
            db.query(DecisionApproval)
            .filter(DecisionApproval.proposal_id == p.id, DecisionApproval.proposal_version == p.version)
            .all()
        )
        approval_items = []
        for a in approvals:
            au = db.query(User).filter(User.id == a.user_id).first()
            approval_items.append(
                {
                    "user_id": str(a.user_id),
                    "username": au.username if au else "",
                    "full_name": au.full_name if au else "",
                    "decision_choice": a.decision_choice,
                    "selected_option_key": a.selected_option_key,
                    "role_at_approval": a.role_at_approval,
                    "comment": a.comment,
                    "created_at": a.created_at.isoformat(),
                }
            )
        serialized_proposals.append(
            {
                "id": str(p.id),
                "title": p.title,
                "problem_summary": p.problem_summary,
                "selected_option_key": p.selected_option_key,
                "recommended_option_key": p.recommended_option_key,
                "reasoning": p.reasoning,
                "technical_implications": p.technical_implications,
                "business_implications": p.business_implications,
                "risks": p.risks,
                "acceptance_criteria": p.acceptance_criteria,
                "status": p.status,
                "version": p.version,
                "options": [
                    {
                        "id": str(o.id),
                        "option_key": o.option_key,
                        "title": o.title,
                        "description": o.description,
                        "architecture_impact": o.architecture_impact,
                        "pros": o.pros,
                        "cons": o.cons,
                        "trade_offs": o.trade_offs,
                        "is_recommended": o.is_recommended,
                    }
                    for o in opts
                ],
                "approvals": approval_items,
            }
        )

    return {
        "id": str(c.id),
        "project_id": str(c.project_id),
        "conflict_code": c.conflict_code,
        "title": c.title,
        "topic": c.topic,
        "conflict_category": c.conflict_category,
        "detected_stage": c.detected_stage,
        "detected_by": c.detected_by,
        "severity": c.severity,
        "status": c.status,
        "affected_modules": c.affected_modules,
        "detected_at": c.detected_at.isoformat(),
        "resolved_at": c.resolved_at.isoformat() if c.resolved_at else None,
        "room_id": str(room.id) if room else None,
        "sides": sides,
        # Ping-pong (direction) conflicts: who changed it which way, oldest first.
        "reversal_history": history_for_conflict(db, c.id),
        "analysis": {
            "summary": latest_analysis.summary,
            "actual_disagreement": latest_analysis.actual_disagreement,
            "factual_vs_preference": latest_analysis.factual_vs_preference,
            "hidden_assumptions": latest_analysis.hidden_assumptions,
            "potential_consequences": latest_analysis.potential_consequences,
            "recommended_resolution": latest_analysis.recommended_resolution,
            "confidence_score": latest_analysis.confidence_score,
            "provider_used": latest_analysis.provider_used,
            "tokens_used": latest_analysis.tokens_used,
            "conflict_type": latest_analysis.conflict_type,
            "missing_information": latest_analysis.missing_information,
            "recommended_next_step": latest_analysis.recommended_next_step,
            "fallback_reason": latest_analysis.fallback_reason,
        }
        if latest_analysis
        else None,
        "proposals": serialized_proposals,
    }


@router.get("/projects/{project_id}/conflicts")
def list_conflicts(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(db, project_id, current_user)
    conflicts = (
        db.query(Conflict)
        .filter(Conflict.project_id == project_id)
        .order_by(Conflict.detected_at.desc())
        .all()
    )
    return [_serialize_conflict(db, c) for c in conflicts]


@router.get("/projects/{project_id}/conflict-hotspots")
def conflict_hotspots(
    project_id: uuid.UUID,
    days: int = 30,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Thrash hotspots: what the team keeps changing back and forth."""
    get_project_with_roles(db, project_id, current_user)
    return {"days": days, "hotspots": hotspots(db, project_id, days=max(1, min(days, 365)))}


@router.get("/conflicts/{conflict_id}")
def get_conflict(
    conflict_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    c = db.query(Conflict).filter(Conflict.id == conflict_id).first()
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conflict not found")
    get_project_with_roles(db, c.project_id, current_user)
    return _serialize_conflict(db, c)


@router.post("/conflicts/{conflict_id}/analyze")
def reanalyze_conflict(
    conflict_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    c = db.query(Conflict).filter(Conflict.id == conflict_id).first()
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conflict not found")
    get_project_with_roles(db, c.project_id, current_user)

    links = db.query(ConflictIntent).filter(ConflictIntent.conflict_id == c.id).all()
    intents = db.query(Intent).filter(Intent.id.in_([l.intent_id for l in links])).all()
    if len(intents) < 2:
        return _serialize_conflict(db, c)

    ps = get_or_create_project_state(db, c.project_id)
    res = detect_semantic_conflict(
        {
            "id": str(intents[0].id),
            "title": intents[0].title,
            "original_prompt": intents[0].original_prompt,
            "affected_modules": intents[0].affected_modules,
            "confidence_score": 0.9,
        },
        [
            {
                "id": str(i.id),
                "title": i.title,
                "original_prompt": i.original_prompt,
                "affected_modules": i.affected_modules,
            }
            for i in intents[1:]
        ],
        ps.validated_state,
    )
    cdata = res.data
    db.add(
        ConflictAnalysis(
            conflict_id=c.id,
            summary=cdata.get("summary") or c.title,
            actual_disagreement=cdata.get("actual_disagreement") or "",
            factual_vs_preference=cdata.get("factual_vs_preference") or "",
            hidden_assumptions=cdata.get("hidden_assumptions") or [],
            potential_consequences=cdata.get("potential_consequences") or "",
            recommended_resolution=cdata.get("recommended_resolution") or "",
            confidence_score=float(cdata.get("confidence_score", 0.9)),
            provider_used=res.provider,
            tokens_used=res.prompt_tokens + res.completion_tokens,
        )
    )
    db.commit()
    return _serialize_conflict(db, c)


@router.post("/conflicts/{conflict_id}/proposals", status_code=status.HTTP_201_CREATED)
def create_proposal(
    conflict_id: uuid.UUID,
    body: ProposalCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    c = db.query(Conflict).filter(Conflict.id == conflict_id).first()
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conflict not found")
    get_project_with_roles(
        db,
        c.project_id,
        current_user,
        required_roles={"project_admin", "product_owner", "developer"},
    )
    room = db.query(DiscussionRoom).filter(DiscussionRoom.conflict_id == c.id).first()
    prev_count = db.query(ResolutionProposal).filter(ResolutionProposal.conflict_id == c.id).count()
    proposal = ResolutionProposal(
        project_id=c.project_id,
        conflict_id=c.id,
        room_id=room.id if room else None,
        title=body.title,
        problem_summary=body.problem_summary,
        selected_option_key=body.recommended_option_key,
        recommended_option_key=body.recommended_option_key,
        reasoning=body.reasoning,
        status="Awaiting Approval",
        version=prev_count + 1,
        created_by_id=current_user.id,
    )
    db.add(proposal)
    db.flush()
    for opt in body.options:
        db.add(
            ProposalOption(
                proposal_id=proposal.id,
                option_key=opt["option_key"],
                title=opt["title"],
                description=opt["description"],
                architecture_impact=opt.get("architecture_impact", ""),
                pros=opt.get("pros", []),
                cons=opt.get("cons", []),
                trade_offs=opt.get("trade_offs", ""),
                is_recommended=opt["option_key"] == body.recommended_option_key,
            )
        )
    db.commit()
    return _serialize_conflict(db, c)
