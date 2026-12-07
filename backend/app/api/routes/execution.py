import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.agents.coding_agents import list_agent_capabilities
from app.api.deps import get_current_user, get_project_with_roles
from app.core.database import get_db
from app.models.consensus import Decision
from app.models.execution import (
    AgentLog,
    AgentRun,
    CodeChange,
    ExecutionTask,
    ImplementationPlan,
    PullRequest,
    ValidationResult,
    ValidationRun,
)
from app.models.identity import User
from app.services.audit import record_audit
from app.services.execution_engine import ACTIVE_STATUSES, TaskBusyError, enqueue_decision_task, run_execution_task

router = APIRouter(tags=["Execution Queue & Central Agent"])


class ExecuteDecisionRequest(BaseModel):
    priority: int = 80
    depends_on_task_ids: list[uuid.UUID] = []
    auto_run: bool = False
    simulate_test_failure: bool = False


class RunTaskRequest(BaseModel):
    simulate_test_failure: bool = False


class PriorityRequest(BaseModel):
    priority: int


def _serialize_task(db: Session, task: ExecutionTask, include_details: bool = False) -> dict:
    dec = db.query(Decision).filter(Decision.id == task.decision_id).first()
    val_runs = (
        db.query(ValidationRun)
        .filter(ValidationRun.task_id == task.id)
        .order_by(ValidationRun.started_at.desc())
        .all()
    )
    latest_val = val_runs[0] if val_runs else None
    pr = db.query(PullRequest).filter(PullRequest.task_id == task.id).order_by(PullRequest.created_at.desc()).first()
    duration_sec = None
    if task.started_at:
        end = task.completed_at or task.updated_at
        duration_sec = max(0, int((end - task.started_at).total_seconds()))

    base = {
        "id": str(task.id),
        "project_id": str(task.project_id),
        "decision_id": str(task.decision_id),
        "decision_code": dec.decision_code if dec else "",
        "source_intent_ids": task.source_intent_ids,
        "contributor_id": str(task.contributor_id) if task.contributor_id else None,
        "priority": task.priority,
        "assigned_agent": task.assigned_agent,
        "execution_mode": task.execution_mode,
        "status": task.status,
        "current_stage": task.current_stage,
        "progress": task.progress,
        "branch_name": task.branch_name,
        "retry_count": task.retry_count,
        "max_retries": task.max_retries,
        "claimed_by": task.claimed_by,
        "heartbeat_at": task.heartbeat_at.isoformat() if task.heartbeat_at else None,
        "error_details": task.error_details,
        "started_at": task.started_at.isoformat() if task.started_at else None,
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
        "duration_sec": duration_sec,
        "validation_status": latest_val.status if latest_val else "pending",
        "validation_run_type": latest_val.run_type if latest_val else None,
        "pull_request_id": str(pr.id) if pr else None,
        "pull_request_number": pr.pr_number if pr else None,
        "created_at": task.created_at.isoformat(),
    }
    if not include_details:
        return base

    plans = db.query(ImplementationPlan).filter(ImplementationPlan.task_id == task.id).all()
    changes = db.query(CodeChange).filter(CodeChange.task_id == task.id).all()
    logs = db.query(AgentLog).filter(AgentLog.task_id == task.id).order_by(AgentLog.created_at.asc()).all()
    runs = db.query(AgentRun).filter(AgentRun.task_id == task.id).all()
    val_details = []
    if latest_val:
        v_results = db.query(ValidationResult).filter(ValidationResult.validation_run_id == latest_val.id).all()
        val_details = [
            {
                "check_type": vr.check_type,
                "check_name": vr.check_name,
                "status": vr.status,
                "output": vr.output,
                "is_blocking": vr.is_blocking,
                "duration_ms": vr.duration_ms,
            }
            for vr in v_results
        ]
    base.update(
        {
            "plans": [
                {
                    "summary": p.summary,
                    "affected_files": p.affected_files,
                    "steps": p.steps,
                    "validation_plan": p.validation_plan,
                }
                for p in plans
            ],
            "code_changes": [
                {
                    "file_path": ch.file_path,
                    "change_type": ch.change_type,
                    "diff_text": ch.diff_text,
                    "lines_added": ch.lines_added,
                    "lines_removed": ch.lines_removed,
                }
                for ch in changes
            ],
            "logs": [
                {
                    "level": l.level,
                    "stage": l.stage,
                    "message": l.message,
                    "created_at": l.created_at.isoformat(),
                }
                for l in logs
            ],
            "agent_runs": [
                {
                    "role": r.agent_role,
                    "provider": r.provider,
                    "model_name": r.model_name,
                    "status": r.status,
                    "tokens": r.prompt_tokens + r.completion_tokens,
                    "cost_usd": r.cost_usd,
                    "error_message": r.error_message,
                }
                for r in runs
            ],
            "validation_runs": [
                {
                    "id": str(v.id),
                    "run_type": v.run_type,
                    "status": v.status,
                    "target_commit_sha": v.target_commit_sha,
                    "passed_checks": v.passed_checks,
                    "failed_checks": v.failed_checks,
                    "total_checks": v.total_checks,
                    "started_at": v.started_at.isoformat(),
                }
                for v in val_runs
            ],
            "validation_results": val_details,
        }
    )
    return base


@router.get("/agents/capabilities")
def get_agent_capabilities(current_user: User = Depends(get_current_user)):
    return list_agent_capabilities()


@router.get("/projects/{project_id}/execution-queue")
def list_execution_queue(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(db, project_id, current_user)
    tasks = (
        db.query(ExecutionTask)
        .filter(ExecutionTask.project_id == project_id)
        .order_by(ExecutionTask.priority.desc(), ExecutionTask.created_at.asc())
        .all()
    )
    return [_serialize_task(db, t) for t in tasks]


@router.post("/decisions/{decision_id}/execute", status_code=status.HTTP_201_CREATED)
def execute_decision(
    decision_id: uuid.UUID,
    body: ExecuteDecisionRequest = ExecuteDecisionRequest(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    decision = db.query(Decision).filter(Decision.id == decision_id).first()
    if not decision:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Decision not found")
    get_project_with_roles(
        db,
        decision.project_id,
        current_user,
        required_roles={"project_admin", "product_owner", "developer"},
    )
    try:
        task, created = enqueue_decision_task(
            db,
            decision=decision,
            actor_id=current_user.id,
            priority=body.priority,
            depends_on_task_ids=body.depends_on_task_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    db.commit()
    if body.auto_run and task.status in {"Queued", "Ready", "Blocked"}:
        try:
            run_execution_task(db, task=task, actor_id=current_user.id, simulate_test_failure=body.simulate_test_failure)
        except TaskBusyError:
            pass  # the background worker picked it up first
        except ValueError as exc:
            db.commit()
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    db.commit()
    db.refresh(task)
    return {"created": created, "task": _serialize_task(db, task, include_details=True)}


@router.get("/execution-tasks/{task_id}")
def get_execution_task(
    task_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = db.query(ExecutionTask).filter(ExecutionTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution task not found")
    get_project_with_roles(db, task.project_id, current_user)
    return _serialize_task(db, task, include_details=True)


@router.post("/execution-tasks/{task_id}/run")
def run_task_endpoint(
    task_id: uuid.UUID,
    body: RunTaskRequest = RunTaskRequest(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = db.query(ExecutionTask).filter(ExecutionTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution task not found")
    get_project_with_roles(
        db,
        task.project_id,
        current_user,
        required_roles={"project_admin", "product_owner", "developer"},
    )
    try:
        run_execution_task(db, task=task, actor_id=current_user.id, simulate_test_failure=body.simulate_test_failure)
    except TaskBusyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    db.commit()
    return _serialize_task(db, task, include_details=True)


@router.post("/execution-tasks/{task_id}/cancel")
def cancel_task(
    task_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = db.query(ExecutionTask).filter(ExecutionTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution task not found")
    get_project_with_roles(db, task.project_id, current_user, required_roles={"project_admin", "product_owner"})
    if task.status in {"Merged", "Completed", "Cancelled"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Cannot cancel a {task.status.lower()} task")
    was_running = task.status in ACTIVE_STATUSES
    task.status = "Cancelled"
    task.current_stage = "cancel_requested" if was_running else "cancelled"
    for pr in db.query(PullRequest).filter(PullRequest.task_id == task.id, PullRequest.status.in_(["Open", "Approved", "Conflict"])):
        pr.status = "Closed"
        pr.merge_gate_status = "blocked"
    record_audit(
        db,
        action="execution.cancelled",
        resource_type="execution_task",
        resource_id=task.id,
        actor_id=current_user.id,
        project_id=task.project_id,
    )
    db.commit()
    return _serialize_task(db, task)


@router.post("/execution-tasks/{task_id}/pause")
def pause_task(
    task_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = db.query(ExecutionTask).filter(ExecutionTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution task not found")
    get_project_with_roles(db, task.project_id, current_user, required_roles={"project_admin", "product_owner"})
    if task.status not in {"Queued", "Ready", "Blocked"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only queued/ready/blocked tasks can be paused")
    task.status = "Paused"
    task.current_stage = "paused"
    db.commit()
    return _serialize_task(db, task)


@router.post("/execution-tasks/{task_id}/resume")
def resume_task(
    task_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = db.query(ExecutionTask).filter(ExecutionTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution task not found")
    get_project_with_roles(db, task.project_id, current_user, required_roles={"project_admin", "product_owner"})
    if task.status != "Paused":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Task is not paused")
    task.status = "Queued"
    task.current_stage = "queued"
    db.commit()
    return _serialize_task(db, task)


@router.post("/execution-tasks/{task_id}/retry")
def retry_task(
    task_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = db.query(ExecutionTask).filter(ExecutionTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution task not found")
    get_project_with_roles(db, task.project_id, current_user, required_roles={"project_admin", "product_owner", "developer"})
    if task.status not in {"Failed", "Requires Human Input", "Blocked"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Task is not in a retryable failure state")
    task.retry_count += 1
    task.status = "Queued"
    task.current_stage = "queued_retry"
    task.error_details = ""
    db.commit()
    try:
        run_execution_task(db, task=task, actor_id=current_user.id, simulate_test_failure=False)
    except TaskBusyError:
        pass  # the background worker picked it up first
    except ValueError as exc:
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    db.commit()
    return _serialize_task(db, task, include_details=True)


@router.patch("/execution-tasks/{task_id}/priority")
def update_task_priority(
    task_id: uuid.UUID,
    body: PriorityRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = db.query(ExecutionTask).filter(ExecutionTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution task not found")
    get_project_with_roles(db, task.project_id, current_user, required_roles={"project_admin", "product_owner"})
    task.priority = body.priority
    db.commit()
    return _serialize_task(db, task)
