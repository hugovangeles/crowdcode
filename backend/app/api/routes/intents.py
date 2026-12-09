import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_project_with_roles
from app.core.database import get_db
from app.models.identity import User
from app.models.intent import Intent, IntentImpact, IntentVersion
from app.services.audit import record_audit
from app.services.consensus import insert_decision
from app.services.intent_engine import analyze_intent, create_intent_record
from app.services.project_state import record_state_transition

router = APIRouter(tags=["Intents"])


class IntentCreateRequest(BaseModel):
    title: str = ""
    original_prompt: str = Field(min_length=4)
    business_goal: str = ""
    desired_behavior: str = ""
    affected_modules: list[str] = Field(default_factory=list)
    priority: str = "medium"
    deadline: str = ""
    acceptance_criteria: list[str] = Field(default_factory=list)
    discussion_context: str = ""
    auto_analyze: bool = True


class IntentUpdateRequest(BaseModel):
    title: str | None = None
    original_prompt: str | None = None
    priority: str | None = None
    affected_modules: list[str] | None = None
    acceptance_criteria: list[str] | None = None
    change_note: str = "Revised intent"


class IntentClarifyRequest(BaseModel):
    clarification: str = Field(min_length=3)
    affected_modules: list[str] | None = None
    acceptance_criteria: list[str] | None = None


def _serialize_intent(db: Session, intent: Intent) -> dict:
    user = db.query(User).filter(User.id == intent.contributor_id).first()
    latest_impact = (
        db.query(IntentImpact)
        .filter(IntentImpact.intent_id == intent.id)
        .order_by(IntentImpact.created_at.desc())
        .first()
    )
    return {
        "id": str(intent.id),
        "project_id": str(intent.project_id),
        "contributor_id": str(intent.contributor_id),
        "contributor": {
            "id": str(user.id),
            "username": user.username,
            "full_name": user.full_name,
            "avatar_color": user.avatar_color,
        }
        if user
        else None,
        "title": intent.title,
        "original_prompt": intent.original_prompt,
        "normalized_description": intent.normalized_description,
        "intent_category": intent.intent_category,
        "business_goal": intent.business_goal,
        "desired_behavior": intent.desired_behavior,
        "affected_modules": intent.affected_modules,
        "affected_entities": intent.affected_entities,
        "affected_apis": intent.affected_apis,
        "data_requirements": intent.data_requirements,
        "performance_constraints": intent.performance_constraints,
        "security_constraints": intent.security_constraints,
        "acceptance_criteria": intent.acceptance_criteria,
        "priority": intent.priority,
        "deadline": intent.deadline,
        "status": intent.status,
        "version": intent.version,
        "created_at": intent.created_at.isoformat(),
        "updated_at": intent.updated_at.isoformat(),
        "impact": {
            "risk_level": latest_impact.risk_level,
            "complexity": latest_impact.complexity,
            "confidence_score": latest_impact.confidence_score,
            "potential_files": latest_impact.potential_files,
            "database_impact": latest_impact.database_impact,
            "security_impact": latest_impact.security_impact,
            "performance_impact": latest_impact.performance_impact,
            "missing_information": latest_impact.missing_information,
            "recommended_next_step": latest_impact.recommended_next_step,
        }
        if latest_impact
        else None,
    }


@router.post("/projects/{project_id}/intents", status_code=status.HTTP_201_CREATED)
def submit_intent(
    project_id: uuid.UUID,
    body: IntentCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(
        db,
        project_id,
        current_user,
        required_roles={"project_admin", "product_owner", "developer"},
    )
    intent, analysis = create_intent_record(
        db,
        project_id=project_id,
        contributor_id=current_user.id,
        original_prompt=body.original_prompt,
        title=body.title,
        affected_modules=body.affected_modules,
        priority=body.priority,
        deadline=body.deadline,
        acceptance_criteria=body.acceptance_criteria,
        discussion_context=body.discussion_context,
        auto_analyze=body.auto_analyze,
    )
    if body.business_goal:
        intent.business_goal = body.business_goal
    if body.desired_behavior:
        intent.desired_behavior = body.desired_behavior
    db.commit()
    db.refresh(intent)
    return {"intent": _serialize_intent(db, intent), "analysis": analysis}


@router.get("/projects/{project_id}/intents")
def list_intents(
    project_id: uuid.UUID,
    status_filter: str | None = Query(default=None, alias="status"),
    category: str | None = Query(default=None),
    priority: str | None = Query(default=None),
    q: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(db, project_id, current_user)
    query = db.query(Intent).filter(Intent.project_id == project_id, Intent.deleted_at.is_(None))
    if status_filter:
        query = query.filter(Intent.status == status_filter)
    if category:
        query = query.filter(Intent.intent_category == category)
    if priority:
        query = query.filter(Intent.priority == priority)
    if q:
        like = f"%{q.strip()}%"
        query = query.filter(or_(Intent.title.ilike(like), Intent.original_prompt.ilike(like)))
    intents = query.order_by(Intent.created_at.desc()).all()
    return [_serialize_intent(db, i) for i in intents]


@router.get("/intents/{intent_id}")
def get_intent(intent_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    intent = db.query(Intent).filter(Intent.id == intent_id, Intent.deleted_at.is_(None)).first()
    if not intent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Intent not found")
    get_project_with_roles(db, intent.project_id, current_user)
    versions = (
        db.query(IntentVersion)
        .filter(IntentVersion.intent_id == intent.id)
        .order_by(IntentVersion.version.desc())
        .all()
    )
    return {
        "intent": _serialize_intent(db, intent),
        "versions": [
            {
                "version": v.version,
                "prompt_snapshot": v.prompt_snapshot,
                "structured_snapshot": v.structured_snapshot,
                "change_note": v.change_note,
                "created_at": v.created_at.isoformat(),
            }
            for v in versions
        ],
    }


@router.patch("/intents/{intent_id}")
def update_intent(
    intent_id: uuid.UUID,
    body: IntentUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    intent = db.query(Intent).filter(Intent.id == intent_id, Intent.deleted_at.is_(None)).first()
    if not intent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Intent not found")
    get_project_with_roles(
        db,
        intent.project_id,
        current_user,
        required_roles={"project_admin", "product_owner", "developer"},
    )
    if body.title is not None:
        intent.title = body.title.strip()
    if body.original_prompt is not None:
        intent.original_prompt = body.original_prompt.strip()
    if body.priority is not None:
        intent.priority = body.priority
    if body.affected_modules is not None:
        intent.affected_modules = body.affected_modules
    if body.acceptance_criteria is not None:
        intent.acceptance_criteria = body.acceptance_criteria
    intent.version += 1

    db.add(
        IntentVersion(
            intent_id=intent.id,
            version=intent.version,
            prompt_snapshot=intent.original_prompt,
            structured_snapshot={"title": intent.title, "affected_modules": intent.affected_modules},
            change_note=body.change_note,
            edited_by_id=current_user.id,
        )
    )
    record_audit(
        db,
        action="intent.revised",
        resource_type="intent",
        resource_id=intent.id,
        actor_id=current_user.id,
        project_id=intent.project_id,
        details={"version": intent.version, "note": body.change_note},
    )
    db.commit()
    return _serialize_intent(db, intent)


@router.post("/intents/{intent_id}/analyze")
def trigger_analyze_intent(
    intent_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    intent = db.query(Intent).filter(Intent.id == intent_id, Intent.deleted_at.is_(None)).first()
    if not intent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Intent not found")
    get_project_with_roles(db, intent.project_id, current_user)
    res = analyze_intent(db, intent, actor_id=current_user.id)
    db.commit()
    return {"intent": _serialize_intent(db, intent), "analysis": res}


@router.post("/intents/{intent_id}/clarify")
def clarify_intent(
    intent_id: uuid.UUID,
    body: IntentClarifyRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    intent = db.query(Intent).filter(Intent.id == intent_id, Intent.deleted_at.is_(None)).first()
    if not intent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Intent not found")
    get_project_with_roles(
        db,
        intent.project_id,
        current_user,
        required_roles={"project_admin", "product_owner", "developer"},
    )
    intent.original_prompt = f"{intent.original_prompt}\nClarification: {body.clarification.strip()}"
    if body.affected_modules is not None:
        intent.affected_modules = body.affected_modules
    if body.acceptance_criteria is not None:
        intent.acceptance_criteria = body.acceptance_criteria
    intent.version += 1
    db.add(
        IntentVersion(
            intent_id=intent.id,
            version=intent.version,
            prompt_snapshot=intent.original_prompt,
            structured_snapshot={"clarification": body.clarification},
            change_note="Contributor clarification",
            edited_by_id=current_user.id,
        )
    )
    res = analyze_intent(db, intent, actor_id=current_user.id)
    db.commit()
    return {"intent": _serialize_intent(db, intent), "analysis": res}


@router.post("/intents/{intent_id}/approve")
def approve_non_conflicting_intent(
    intent_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Approve a Ready (non-conflicting) intent directly into an immutable Decision Record."""
    intent = db.query(Intent).filter(Intent.id == intent_id, Intent.deleted_at.is_(None)).first()
    if not intent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Intent not found")
    _, roles = get_project_with_roles(
        db,
        intent.project_id,
        current_user,
        required_roles={"project_admin", "product_owner"},
    )
    return approve_intent_record(db, intent, current_user, roles)


def approve_intent_record(db: Session, intent: Intent, current_user: User, roles: list[str], reason: str = "") -> dict:
    """The approval itself, after the caller checked who may approve (a PO/admin click, or the project's auto-merge
    setting for agent-session changes)."""
    if intent.status == "Conflict Detected":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot bypass conflict resolution: resolve the active Conflict first.",
        )
    if intent.status not in {"Ready", "Submitted"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Intent in status {intent.status} cannot be directly approved")

    decision, _ = insert_decision(
        db,
        project_id=intent.project_id,
        conflict_ids=[],
        related_intent_ids=[str(intent.id)],
        final_agreed_behavior=intent.normalized_description or intent.original_prompt,
        rejected_alternatives=[],
        reasons=reason or "Non-conflicting Ready intent approved by Product Owner / Admin",
        risks_accepted=[],
        approvers=[{"user_id": str(current_user.id), "username": current_user.username, "role": ",".join(roles)}],
        acceptance_criteria=intent.acceptance_criteria,
        status="Approved",
        version=1,
    )
    intent.status = "Approved"
    state_ver = record_state_transition(
        db,
        project_id=intent.project_id,
        state_layer="approved_target",
        mutator=lambda doc: {
            **doc,
            "decisions": {
                **doc.get("decisions", {}),
                "active": doc.get("decisions", {}).get("active", [])
                + [{"decision_id": str(decision.id), "decision_code": decision.decision_code, "behavior": decision.final_agreed_behavior}],
            },
        },
        diff_summary=f"{decision.decision_code} approved for intent {intent.title}",
        change_reason="Direct approval of compatible intent",
        actor_id=current_user.id,
        decision_id=decision.id,
    )
    decision.project_state_version = state_ver.version
    record_audit(
        db,
        action="intent.approved",
        resource_type="decision",
        resource_id=decision.id,
        actor_id=current_user.id,
        project_id=intent.project_id,
        details={"intent_id": str(intent.id), "decision_code": decision.decision_code},
    )
    db.commit()
    return {"status": "approved", "decision_id": str(decision.id), "decision_code": decision.decision_code}
