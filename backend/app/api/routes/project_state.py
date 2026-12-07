import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_project_with_roles
from app.core.database import get_db
from app.models.identity import User
from app.models.state import ProjectStateVersion
from app.services.project_state import compare_state_versions, get_or_create_project_state

router = APIRouter(tags=["Project State"])


class StateCompareRequest(BaseModel):
    from_version: int
    to_version: int


@router.get("/projects/{project_id}/state")
def get_project_state(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(db, project_id, current_user)
    ps = get_or_create_project_state(db, project_id)
    db.commit()
    return {
        "project_id": str(ps.project_id),
        "current_version": ps.current_version,
        "updated_at": ps.updated_at.isoformat(),
        "proposed_state": ps.proposed_state,
        "approved_target_state": ps.approved_target_state,
        "implemented_state": ps.implemented_state,
        "validated_state": ps.validated_state,
    }


@router.get("/projects/{project_id}/state/versions")
def list_state_versions(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(db, project_id, current_user)
    versions = (
        db.query(ProjectStateVersion)
        .filter(ProjectStateVersion.project_id == project_id)
        .order_by(ProjectStateVersion.version.desc())
        .all()
    )
    return [
        {
            "id": str(v.id),
            "version": v.version,
            "state_layer": v.state_layer,
            "diff_summary": v.diff_summary,
            "change_reason": v.change_reason,
            "decision_id": str(v.decision_id) if v.decision_id else None,
            "execution_task_id": str(v.execution_task_id) if v.execution_task_id else None,
            "git_commit_sha": v.git_commit_sha,
            "snapshot": v.snapshot,
            "created_at": v.created_at.isoformat(),
        }
        for v in versions
    ]


@router.post("/projects/{project_id}/state/compare")
def compare_project_states(
    project_id: uuid.UUID,
    body: StateCompareRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(db, project_id, current_user)
    v1 = (
        db.query(ProjectStateVersion)
        .filter(ProjectStateVersion.project_id == project_id, ProjectStateVersion.version == body.from_version)
        .first()
    )
    v2 = (
        db.query(ProjectStateVersion)
        .filter(ProjectStateVersion.project_id == project_id, ProjectStateVersion.version == body.to_version)
        .first()
    )
    if not v1 or not v2:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="One or both state versions not found")
    return compare_state_versions(v1, v2)
