import copy
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.models.state import ProjectState, ProjectStateVersion, default_state_doc
from app.services.realtime import ws_manager


def get_or_create_project_state(db: Session, project_id: uuid.UUID, for_update: bool = False) -> ProjectState:
    q = db.query(ProjectState).filter(ProjectState.project_id == project_id)
    if for_update:
        # Row lock on PostgreSQL; SQLite serialises writers and rejects stale WAL snapshots.
        q = q.with_for_update().populate_existing()
    ps = q.first()
    if not ps:
        doc = default_state_doc()
        ps = ProjectState(
            project_id=project_id,
            current_version=1,
            proposed_state=copy.deepcopy(doc),
            approved_target_state=copy.deepcopy(doc),
            implemented_state=copy.deepcopy(doc),
            validated_state=copy.deepcopy(doc),
        )
        db.add(ps)
        db.flush()
    return ps


def record_state_transition(
    db: Session,
    *,
    project_id: uuid.UUID,
    state_layer: str,  # proposed | approved_target | implemented | validated
    mutator: callable,
    diff_summary: str,
    change_reason: str,
    actor_id: uuid.UUID | None = None,
    decision_id: uuid.UUID | None = None,
    execution_task_id: uuid.UUID | None = None,
    git_commit_sha: str = "",
) -> ProjectStateVersion:
    ps = get_or_create_project_state(db, project_id, for_update=True)
    layer_attr = {
        "proposed": "proposed_state",
        "approved_target": "approved_target_state",
        "implemented": "implemented_state",
        "validated": "validated_state",
    }[state_layer]

    current_doc = copy.deepcopy(getattr(ps, layer_attr) or default_state_doc())
    updated_doc = mutator(current_doc)
    setattr(ps, layer_attr, updated_doc)
    ps.current_version += 1

    ver = ProjectStateVersion(
        project_state_id=ps.id,
        project_id=project_id,
        version=ps.current_version,
        state_layer=state_layer,
        snapshot=updated_doc,
        diff_summary=diff_summary,
        change_reason=change_reason,
        decision_id=decision_id,
        execution_task_id=execution_task_id,
        git_commit_sha=git_commit_sha,
        created_by_id=actor_id,
    )
    db.add(ver)
    db.flush()
    ws_manager.emit_sync(
        str(project_id),
        "project_state.updated",
        {
            "version": ps.current_version,
            "state_layer": state_layer,
            "diff_summary": diff_summary,
        },
    )
    return ver


def compare_state_versions(v1: ProjectStateVersion, v2: ProjectStateVersion) -> dict[str, Any]:
    s1 = v1.snapshot or {}
    s2 = v2.snapshot or {}
    diffs: list[dict[str, Any]] = []
    sections = sorted(set(s1.keys()) | set(s2.keys()))
    for sec in sections:
        val1 = s1.get(sec)
        val2 = s2.get(sec)
        if val1 != val2:
            diffs.append({"section": sec, "before": val1, "after": val2})
    return {
        "from_version": v1.version,
        "to_version": v2.version,
        "from_layer": v1.state_layer,
        "to_layer": v2.state_layer,
        "changed_sections": diffs,
        "summary": v2.diff_summary,
        "decision_id": str(v2.decision_id) if v2.decision_id else None,
        "execution_task_id": str(v2.execution_task_id) if v2.execution_task_id else None,
        "git_commit_sha": v2.git_commit_sha,
    }
