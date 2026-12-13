"""Agent registry, opencode compatibility, project rule, L0 precheck, footprints and shift-left metrics."""

from __future__ import annotations

import uuid
from collections import Counter
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agent_platform.project_rule import draft_precheck, sync_agents_md
from app.agent_platform.registry import (
    _builtin_specs,
    intent_spent_ntd,
    invalidate_project_config,
    project_config,
    registry_public_view,
)
from app.api.deps import get_current_user, get_project_with_roles
from app.core.database import get_db
from app.models.conflict import Conflict
from app.models.consensus import Decision
from app.models.execution import AgentLog, ExecutionTask
from app.models.identity import ProjectSettings, User
from app.models.intent import Intent
from app.services.audit import record_audit
from app.services.footprint import build_footprint, footprint_out, hot_files, latest_footprint

router = APIRouter(tags=["agent-platform"])

STAGES = ["L0", "L1", "L2", "L3", "L4", "L5"]


def _settings(db: Session, project_id: uuid.UUID) -> ProjectSettings:
    ps = db.query(ProjectSettings).filter(ProjectSettings.project_id == project_id).first()
    if ps is None:
        ps = ProjectSettings(project_id=project_id)
        db.add(ps)
        db.flush()
    return ps


@router.get("/projects/{project_id}/agents")
def list_agents(project_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_project_with_roles(db, project_id, current_user)
    invalidate_project_config(project_id)
    return registry_public_view(db, project_id)


class AgentOverrideRequest(BaseModel):
    model: str | None = Field(default=None, max_length=200)
    system: str | None = Field(default=None, max_length=20000)
    steps: int | None = Field(default=None, ge=1, le=50)
    disabled: bool | None = None
    reset: bool = False


@router.put("/projects/{project_id}/agents/{agent_id}")
def override_agent(
    project_id: uuid.UUID,
    agent_id: str,
    body: AgentOverrideRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project, _ = get_project_with_roles(db, project_id, current_user, required_roles={"project_admin"})
    if agent_id not in _builtin_specs():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown CrowdCode agent")
    ps = _settings(db, project_id)
    overrides = dict(ps.agent_overrides or {})
    if body.reset:
        overrides.pop(agent_id, None)
    else:
        patch = {k: v for k, v in body.model_dump(exclude={"reset"}).items() if v is not None}
        if patch.get("model") == "":
            patch.pop("model")
        overrides[agent_id] = {**overrides.get(agent_id, {}), **patch}
    ps.agent_overrides = overrides
    record_audit(
        db,
        action="agent.override_updated",
        resource_type="agent",
        resource_id=agent_id,
        actor_id=current_user.id,
        organization_id=project.organization_id,
        project_id=project_id,
        details={"reset": body.reset, "fields": sorted(k for k in body.model_dump(exclude_none=True) if k != "reset")},
    )
    db.commit()
    invalidate_project_config(project_id)
    return registry_public_view(db, project_id)


@router.get("/projects/{project_id}/opencode-config")
def opencode_config(project_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_project_with_roles(db, project_id, current_user)
    return project_config(db, project_id, fresh=True).public_view()


@router.post("/projects/{project_id}/project-rule/sync")
def sync_project_rule(project_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    project, _ = get_project_with_roles(db, project_id, current_user, required_roles={"project_admin"})
    ps = _settings(db, project_id)
    if not (ps.project_rule or "").strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The project rule is empty")
    result = sync_agents_md(db, project, ps)
    record_audit(
        db,
        action="project_rule.synced",
        resource_type="project",
        resource_id=project_id,
        actor_id=current_user.id,
        organization_id=project.organization_id,
        project_id=project_id,
        details=result,
    )
    db.commit()
    invalidate_project_config(project_id)
    return result


class PrecheckRequest(BaseModel):
    draft: str = Field(max_length=20000)


@router.post("/projects/{project_id}/intents/precheck")
def precheck_draft(
    project_id: uuid.UUID,
    body: PrecheckRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """L0 Draft Copilot. Read-only and stored nowhere; never compares with other people's intents."""
    get_project_with_roles(db, project_id, current_user)
    ps = _settings(db, project_id)
    decisions = (
        db.query(Decision)
        .filter(Decision.project_id == project_id, Decision.status == "Approved")
        .order_by(Decision.created_at.desc())
        .limit(50)
        .all()
    )
    hints = draft_precheck(
        body.draft,
        [{"decision_code": d.decision_code, "behavior": d.final_agreed_behavior} for d in decisions],
        ps.project_rule or "",
    )
    if hints:
        from app.services.tutorial import note_l0_hints

        note_l0_hints(db, project_id, current_user, hints)
    return {"stage": "L0", "agent": "draft-copilot", "hints": hints, "checked": {"decisions": len(decisions), "project_rule": bool(ps.project_rule)}}


@router.get("/intents/{intent_id}/footprint")
def get_footprint(intent_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    intent = db.query(Intent).filter(Intent.id == intent_id, Intent.deleted_at.is_(None)).first()
    if not intent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Intent not found")
    get_project_with_roles(db, intent.project_id, current_user)
    return {"intent_id": str(intent.id), "footprint": footprint_out(latest_footprint(db, intent))}


@router.post("/intents/{intent_id}/footprint")
def rebuild_footprint(intent_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    intent = db.query(Intent).filter(Intent.id == intent_id, Intent.deleted_at.is_(None)).first()
    if not intent:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Intent not found")
    get_project_with_roles(db, intent.project_id, current_user, required_roles={"developer", "product_owner", "project_admin"})
    fp = build_footprint(db, intent)
    db.commit()
    return {"intent_id": str(intent.id), "footprint": footprint_out(fp)}


@router.get("/projects/{project_id}/hot-files")
def get_hot_files(project_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Shared files many changes touch (router, config, registries): not counted as conflicts, with a split suggestion."""
    get_project_with_roles(db, project_id, current_user)
    return {"files": hot_files(db, project_id)}


def shift_left_metrics(db: Session, project_id: uuid.UUID) -> dict[str, Any]:
    conflicts = db.query(Conflict).filter(Conflict.project_id == project_id).all()
    by_stage = Counter(c.detected_stage or "L1" for c in conflicts)
    merge_logs = (
        db.query(AgentLog.task_id)
        .join(ExecutionTask, ExecutionTask.id == AgentLog.task_id)
        .filter(ExecutionTask.project_id == project_id, AgentLog.stage == "merge_gate", AgentLog.level == "ERROR",
                AgentLog.message.like("Git conflict%"))
        .distinct()
        .all()
    )
    merge_conflicts = len(merge_logs)
    by_stage["L5"] += merge_conflicts
    total = sum(by_stage.values())
    early = sum(by_stage[s] for s in ("L0", "L1", "L2", "L3"))
    ps = _settings(db, project_id)
    intents = db.query(Intent).filter(Intent.project_id == project_id, Intent.deleted_at.is_(None)).all()
    rate = ps.usd_to_ntd_rate or 32.0
    costs = sorted(intent_spent_ntd(db, i.id, rate) for i in intents)
    over = sum(1 for c in costs if ps.ai_budget_per_intent_ntd and c >= ps.ai_budget_per_intent_ntd)
    return {
        "conflicts_by_stage": {s: by_stage.get(s, 0) for s in STAGES},
        "total_conflicts": total,
        "caught_before_code": early,
        "shift_left_ratio": round(early / total, 3) if total else None,
        "merge_conflicts": merge_conflicts,
        "resource_conflicts": sum(1 for c in conflicts if c.conflict_category == "Resource Conflict"),
        "ai_cost_per_intent_ntd": {
            "median": costs[len(costs) // 2] if costs else 0.0,
            "max": costs[-1] if costs else 0.0,
            "budget": ps.ai_budget_per_intent_ntd,
            "intents_at_budget": over,
            "usd_to_ntd_rate": rate,
        },
        "conflict_sensitivity": ps.conflict_sensitivity,
    }


@router.get("/projects/{project_id}/shift-left")
def get_shift_left(project_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_project_with_roles(db, project_id, current_user)
    return shift_left_metrics(db, project_id)
