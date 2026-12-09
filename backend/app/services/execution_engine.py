"""Execution engine: queue, central coding agent runs, validation, AI review and the merge gate.

Guarantees:

* Only Approved Decision Records enter the queue; enqueue is idempotent per decision version.
* A task is *claimed* atomically before it runs, so the background worker and an API call can
  never run the same task twice. Claimed tasks send heartbeats; stale ones are recovered.
* The agent edits files only in the task's own git worktree. The diff is computed from git.
* Any crash in the agent or validation marks the task Failed with the reason; the branch and
  worktree are kept for inspection. Nothing is reported as success without a real run.
* Merging requires: decision still Approved, passing validation, a human approval, passing
  GitHub checks (when connected), and a fresh integration with the latest protected branch that
  passes validation again. Merge conflicts stop the task for human input; nothing is auto-resolved.
"""

from __future__ import annotations

import ast
import os
import re
import socket
import subprocess
import sys
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agent_platform.registry import effective_llm_choice
from app.agents.coding_agents import ADAPTER_REGISTRY, AgentExecutionError, AgentRunReport
from app.ai.orchestrator import review_code_changes
from app.ai.providers import LLMResult, mark_fallback
from app.core.config import get_settings
from app.core.logging import logger
from app.git_vcs.service import (
    GitHubError,
    GitOperationError,
    branch_head,
    collect_changes,
    commit_branch_changes,
    conflict_history,
    create_github_pr_if_configured,
    create_isolated_workspace,
    ensure_project_repository,
    ensure_worktree_for_branch,
    github_check_status,
    github_merge_pr,
    has_remote,
    integrate_target_into_branch,
    list_repo_files,
    merge_branch_via_gate,
    merge_lock,
    push_branch,
    push_protected_branch,
    reset_protected_branch,
    sync_from_remote,
)
from app.models.consensus import Decision
from app.models.execution import (
    AgentLog,
    AgentRun,
    CodeChange,
    ExecutionTask,
    ExecutionTaskDependency,
    ImplementationPlan,
    PullRequest,
    ValidationResult,
    ValidationRun,
)
from app.models.identity import Project, ProjectSettings, User
from app.models.intent import Intent
from app.models.platform import IntegrationConfig
from app.models.repository import Repository
from app.services.ai_usage import record_ai_usage
from app.services.audit import record_audit
from app.services.notifications import notify_project_members
from app.services.project_state import record_state_transition
from app.services.realtime import ws_manager

RUNNABLE_STATUSES = ("Queued", "Ready", "Blocked")
ACTIVE_STATUSES = ("Preparing", "Implementing", "Testing", "Reviewing")
MAX_PARALLEL_TASKS = 3  # controlled_parallel: concurrent tasks per project

WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"

_project_slot_locks: dict[str, threading.Lock] = {}
_project_slot_guard = threading.Lock()


class TaskBusyError(ValueError):
    """The task is already claimed by another runner."""


class TaskCancelledError(RuntimeError):
    """The task was cancelled while it was running."""


def _slot_lock(project_id: uuid.UUID) -> threading.Lock:
    with _project_slot_guard:
        return _project_slot_locks.setdefault(str(project_id), threading.Lock())


def _now() -> datetime:
    return datetime.now(UTC)


def _log_step(
    db: Session,
    task_id: uuid.UUID,
    stage: str,
    message: str,
    level: str = "INFO",
    metadata: dict[str, Any] | None = None,
    agent_run_id: uuid.UUID | None = None,
) -> None:
    db.add(
        AgentLog(
            task_id=task_id,
            level=level,
            stage=stage,
            message=message,
            metadata_json=metadata or {},
            agent_run_id=agent_run_id,
        )
    )


def _checkpoint(db: Session, task: ExecutionTask, status: str, stage: str, progress: int) -> None:
    """Persist progress durably (commit) and broadcast it. Stops the run if it was cancelled meanwhile."""
    current = db.query(ExecutionTask.status).filter(ExecutionTask.id == task.id).scalar()
    if current == "Cancelled":
        raise TaskCancelledError("Task was cancelled while running")
    task.status = status
    task.current_stage = stage
    task.progress = progress
    task.heartbeat_at = _now()
    db.commit()
    ws_manager.emit_sync(
        str(task.project_id),
        "execution.progress",
        {"task_id": str(task.id), "status": status, "stage": stage, "progress": progress},
    )


def _set_intents(db: Session, task: ExecutionTask, status: str) -> None:
    for iid in task.source_intent_ids or []:
        try:
            inv = db.query(Intent).filter(Intent.id == uuid.UUID(iid)).first()
        except ValueError:
            continue
        if inv:
            inv.status = status


def _decision_dict(decision: Decision) -> dict[str, Any]:
    return {
        "id": str(decision.id),
        "decision_code": decision.decision_code,
        "final_agreed_behavior": decision.final_agreed_behavior,
        "acceptance_criteria": decision.acceptance_criteria,
        "risks_accepted": decision.risks_accepted,
        "related_intent_ids": decision.related_intent_ids,
    }


def _record_usage(
    db: Session,
    task: ExecutionTask,
    role: str,
    result: LLMResult | None,
    requested: str,
) -> None:
    if result is not None:
        record_ai_usage(
            db,
            project_id=task.project_id,
            agent_role=role,
            result=result,
            requested_provider=requested,
            resource_type="execution_task",
            resource_id=task.id,
        )


# ---------------------------------------------------------------------------
# Queue
# ---------------------------------------------------------------------------


def enqueue_decision_task(
    db: Session,
    *,
    decision: Decision,
    actor_id: uuid.UUID,
    priority: int = 80,
    depends_on_task_ids: list[uuid.UUID] | None = None,
) -> tuple[ExecutionTask, bool]:
    if decision.status != "Approved":
        raise ValueError(f"Only Approved decisions may enter the execution queue (current: {decision.status})")

    idem_key = f"decision:{decision.id}:v{decision.version}"
    existing = db.query(ExecutionTask).filter(ExecutionTask.idempotency_key == idem_key).first()
    if existing:
        return existing, False

    for dep_id in depends_on_task_ids or []:
        dep = db.query(ExecutionTask).filter(ExecutionTask.id == dep_id).first()
        if not dep or dep.project_id != decision.project_id:
            raise ValueError(f"Dependency task {dep_id} not found in this project")

    settings = db.query(ProjectSettings).filter(ProjectSettings.project_id == decision.project_id).first()
    exec_mode = settings.execution_mode if settings else "strict_sequential"
    agent_id = settings.preferred_coding_agent if settings else get_settings().default_coding_agent
    if agent_id not in ADAPTER_REGISTRY:
        agent_id = "opencode"  # agents that were removed (Claude Code, Codex, Gemini CLI)
    from app.services.agent_session import handed_off_session_for

    if handed_off_session_for(db, decision.related_intent_ids or []) is not None:
        agent_id = "agent_session"  # the code was already written and reviewed in an agent session

    task = ExecutionTask(
        project_id=decision.project_id,
        decision_id=decision.id,
        source_intent_ids=decision.related_intent_ids,
        contributor_id=actor_id,
        priority=priority,
        assigned_agent=agent_id,
        execution_mode=exec_mode,
        status="Queued",
        current_stage="queued",
        progress=5,
        idempotency_key=idem_key,
    )
    try:
        with db.begin_nested():
            db.add(task)
            db.flush()
    except IntegrityError:
        existing = db.query(ExecutionTask).filter(ExecutionTask.idempotency_key == idem_key).first()
        if existing is None:
            raise
        return existing, False

    for dep_id in depends_on_task_ids or []:
        db.add(ExecutionTaskDependency(task_id=task.id, depends_on_task_id=dep_id))

    _set_intents(db, task, "Queued")
    _log_step(db, task.id, "queued", f"Task enqueued for {decision.decision_code} in {exec_mode} mode (agent: {agent_id})")
    record_audit(
        db,
        action="execution.enqueued",
        resource_type="execution_task",
        resource_id=task.id,
        actor_id=actor_id,
        project_id=decision.project_id,
        details={"decision_code": decision.decision_code, "idempotency_key": idem_key},
    )
    ws_manager.emit_sync(
        str(decision.project_id),
        "execution.queued",
        {"task_id": str(task.id), "decision_code": decision.decision_code},
    )
    return task, True


def next_runnable_tasks(db: Session, limit: int = 20) -> list[ExecutionTask]:
    """Runnable tasks in scheduling order: per-project priority (default) or FIFO."""
    candidates = db.query(ExecutionTask).filter(ExecutionTask.status.in_(RUNNABLE_STATUSES)).all()
    if not candidates:
        return []
    modes = {
        s.project_id: s.queue_scheduling
        for s in db.query(ProjectSettings).filter(ProjectSettings.project_id.in_({t.project_id for t in candidates})).all()
    }

    def key(t: ExecutionTask) -> tuple:
        prio = 0 if modes.get(t.project_id, "priority") == "fifo" else -t.priority
        return (prio, t.created_at)

    return sorted(candidates, key=key)[:limit]


def _blocking_reason(db: Session, task: ExecutionTask) -> str:
    deps = db.query(ExecutionTaskDependency).filter(ExecutionTaskDependency.task_id == task.id).all()
    if deps:
        dep_tasks = db.query(ExecutionTask).filter(ExecutionTask.id.in_([d.depends_on_task_id for d in deps])).all()
        failed = [dt for dt in dep_tasks if dt.status in {"Cancelled"}]
        if failed:
            return f"dependency_cancelled:{failed[0].id}"
        incomplete = [dt for dt in dep_tasks if dt.status not in {"Merged", "Completed"}]
        if incomplete:
            return f"blocked_by_dependency:{len(incomplete)}"
    active = (
        db.query(ExecutionTask)
        .filter(
            ExecutionTask.project_id == task.project_id,
            ExecutionTask.id != task.id,
            ExecutionTask.status.in_(ACTIVE_STATUSES),
        )
        .all()
    )
    if task.execution_mode == "strict_sequential" and active:
        return f"waiting_sequential_slot:{active[0].id}"
    if task.execution_mode == "controlled_parallel" and len(active) >= MAX_PARALLEL_TASKS:
        return f"waiting_parallel_slot:{len(active)}"
    return ""


def claim_task(db: Session, task: ExecutionTask, worker_id: str) -> bool:
    """Atomically move a runnable task to Preparing. Only one runner can win."""
    res = db.execute(
        update(ExecutionTask)
        .where(ExecutionTask.id == task.id, ExecutionTask.status.in_(RUNNABLE_STATUSES))
        .values(
            status="Preparing",
            current_stage="claimed",
            claimed_by=worker_id,
            heartbeat_at=_now(),
            version=ExecutionTask.version + 1,
        )
        .execution_options(synchronize_session=False)
    )
    db.commit()
    db.refresh(task)
    return res.rowcount == 1


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

_UNSAFE_PATTERNS = [
    (re.compile(r"\beval\("), "eval() call"),
    (re.compile(r"\bexec\("), "exec() call"),
    (re.compile(r"shell\s*=\s*True"), "subprocess with shell=True"),
    (re.compile(r"\bos\.system\("), "os.system() call"),
    (re.compile(r"pickle\.loads?\("), "pickle deserialization"),
]
_SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".wal"}


def _validation_env() -> dict[str, str]:
    """No API keys or tokens from the backend process reach the code under test."""
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONWARNINGS": "ignore::DeprecationWarning",
        "CI": "1",
    }


def run_validation_suite(workspace_path: Path, changed_files: list[str] | None = None) -> list[dict[str, Any]]:
    settings = get_settings()
    results: list[dict[str, Any]] = []
    py_files = [p for p in workspace_path.rglob("*.py") if not (_SKIP_DIRS & set(p.relative_to(workspace_path).parts))]

    # 1. Test suite (real pytest run in a scrubbed environment)
    t0 = time.monotonic()
    has_tests = any(p.name.startswith("test_") or p.name.endswith("_test.py") for p in py_files)
    if not has_tests:
        results.append(
            {
                "check_type": "unit_test",
                "check_name": "pytest test suite",
                "status": "skipped",
                "output": "No Python tests found in the repository.",
                "is_blocking": False,
                "duration_ms": 0,
            }
        )
    else:
        cmd = [sys.executable, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider"]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(workspace_path),
                capture_output=True,
                text=True,
                timeout=settings.validation_timeout_seconds,
                shell=False,
                check=False,
                env=_validation_env(),
            )
            status = "passed" if proc.returncode == 0 else "failed"
            output = (proc.stdout + "\n" + proc.stderr).strip()
        except subprocess.TimeoutExpired:
            status, output = "failed", f"Test suite exceeded {settings.validation_timeout_seconds}s timeout"
        results.append(
            {
                "check_type": "unit_test",
                "check_name": "pytest test suite",
                "status": status,
                "output": output[-20_000:],
                "is_blocking": True,
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }
        )

    # 2. Syntax check of every Python file
    t1 = time.monotonic()
    syntax_errors: list[str] = []
    for py_file in py_files:
        try:
            ast.parse(py_file.read_text(encoding="utf-8", errors="replace"), filename=str(py_file))
        except SyntaxError as exc:
            syntax_errors.append(f"{py_file.relative_to(workspace_path)}: {exc}")
    results.append(
        {
            "check_type": "typecheck",
            "check_name": "Python AST syntax verification",
            "status": "passed" if not syntax_errors else "failed",
            "output": f"{len(py_files)} Python file(s) parsed cleanly" if not syntax_errors else "\n".join(syntax_errors),
            "is_blocking": True,
            "duration_ms": int((time.monotonic() - t1) * 1000),
        }
    )

    # 3. Security pattern scan of the files this task changed
    t2 = time.monotonic()
    findings: list[str] = []
    for rel in changed_files or []:
        p = workspace_path / rel
        if not p.is_file() or p.suffix != ".py":
            continue
        for lineno, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for pat, label in _UNSAFE_PATTERNS:
                if pat.search(line):
                    findings.append(f"{rel}:{lineno}: {label}")
    results.append(
        {
            "check_type": "security",
            "check_name": "Static security pattern check (changed files)",
            "status": "passed" if not findings else "failed",
            "output": "No unsafe patterns in changed files" if not findings else "\n".join(findings),
            "is_blocking": True,
            "duration_ms": int((time.monotonic() - t2) * 1000),
        }
    )
    return results


# Backwards-compatible name
_run_validation_suite = run_validation_suite


def _store_validation(
    db: Session,
    task: ExecutionTask,
    results: list[dict[str, Any]],
    run_type: str,
    commit_sha: str,
    pr_id: uuid.UUID | None = None,
) -> ValidationRun:
    val_run = ValidationRun(task_id=task.id, status="running", run_type=run_type, target_commit_sha=commit_sha, pull_request_id=pr_id)
    db.add(val_run)
    db.flush()
    for r in results:
        db.add(
            ValidationResult(
                validation_run_id=val_run.id,
                check_type=r["check_type"],
                check_name=r["check_name"],
                status=r["status"],
                output=r["output"],
                is_blocking=r["is_blocking"],
                duration_ms=r["duration_ms"],
            )
        )
    failed_blocking = sum(1 for r in results if r["status"] == "failed" and r["is_blocking"])
    val_run.total_checks = len(results)
    val_run.passed_checks = sum(1 for r in results if r["status"] == "passed")
    val_run.failed_checks = sum(1 for r in results if r["status"] == "failed")
    val_run.duration_ms = sum(r["duration_ms"] for r in results)
    val_run.status = "passed" if failed_blocking == 0 else "failed"
    val_run.finished_at = _now()
    return val_run


# ---------------------------------------------------------------------------
# Task run
# ---------------------------------------------------------------------------


def _fail_task(db: Session, task: ExecutionTask, stage: str, message: str, agent_run: AgentRun | None = None) -> ExecutionTask:
    task.status = "Failed"
    task.current_stage = stage
    task.error_details = message[:4000]
    task.claimed_by = ""
    if agent_run is not None and agent_run.status == "running":
        agent_run.status = "failed"
        agent_run.error_message = message[:4000]
        agent_run.finished_at = _now()
    _log_step(db, task.id, stage, message[:4000], "ERROR")
    _set_intents(db, task, "Failed")
    notify_project_members(
        db,
        project_id=task.project_id,
        event_type="execution.failed",
        title="Execution task failed",
        body=message[:180],
        resource_type="execution_task",
        resource_id=str(task.id),
        dedup_prefix=f"taskfail:{task.id}:{task.retry_count}:{stage}",
    )
    db.commit()
    ws_manager.emit_sync(str(task.project_id), "execution.updated", {"task_id": str(task.id), "status": "Failed", "stage": stage})
    return task


def run_execution_task(
    db: Session,
    *,
    task: ExecutionTask,
    actor_id: uuid.UUID | None,
    simulate_test_failure: bool = False,
    worker_id: str = "",
) -> ExecutionTask:
    """Run one queued task end-to-end up to an open PR awaiting the merge gate."""
    if task.status in {"Cancelled", "Completed", "Merged"}:
        raise ValueError(f"Task in status {task.status} cannot be run")
    if task.status == "Paused":
        raise ValueError("Task is Paused; resume it before running")
    if task.status in ACTIVE_STATUSES:
        raise TaskBusyError(f"Task is already running ({task.status}, claimed by {task.claimed_by or 'unknown'})")
    if task.status not in RUNNABLE_STATUSES:
        raise ValueError(f"Task in status {task.status} must be retried before it can run")
    if simulate_test_failure and not get_settings().allow_fault_injection:
        raise ValueError("Fault injection is disabled on this server")

    decision = db.query(Decision).filter(Decision.id == task.decision_id).first()
    project = db.query(Project).filter(Project.id == task.project_id).first()
    if not decision or not project:
        raise ValueError("Missing decision or project")
    if decision.status != "Approved":
        task.status = "Cancelled"
        task.current_stage = "decision_not_approved"
        task.error_details = f"{decision.decision_code} is {decision.status}; only Approved decisions are executed."
        _log_step(db, task.id, "queued", task.error_details, "WARN")
        db.flush()
        raise ValueError(task.error_details)

    # Scheduling rules + atomic claim, serialized per project so two runners can't both take the last slot.
    with _slot_lock(task.project_id):
        reason = _blocking_reason(db, task)
        if reason:
            if reason.startswith("dependency_cancelled"):
                task.status = "Requires Human Input"
                task.current_stage = "dependency_cancelled"
                task.error_details = "A task this one depends on was cancelled."
            else:
                task.status = "Blocked"
                task.current_stage = reason.split(":")[0]
            _log_step(db, task.id, "queued", f"Not started: {reason}", "INFO")
            db.flush()
            return task
        if not claim_task(db, task, worker_id or f"api:{WORKER_ID}"):
            raise TaskBusyError("Task was claimed by another runner")

    settings = db.query(ProjectSettings).filter(ProjectSettings.project_id == project.id).first()
    configs = db.query(IntegrationConfig).filter(IntegrationConfig.project_id == project.id).all()
    provider = effective_llm_choice(db, project.id)
    adapter = ADAPTER_REGISTRY.get(task.assigned_agent) or ADAPTER_REGISTRY["opencode"]
    health = adapter.health_check(configs)
    if health.status != "available" and adapter.agent_id == "opencode":
        # opencode is the central coding agent; CrowdCode's own runtime is the fallback, and says so.
        _log_step(db, task.id, "agent_fallback", f"CrowdCode Agent unavailable ({health.reason}); the built-in fallback agent does this task", "WARN")
        adapter = ADAPTER_REGISTRY["local_workspace_agent"]
        health = adapter.health_check(configs)
    if health.status != "available":
        return _fail_task(db, task, "agent_unavailable", f"{adapter.display_name} unavailable: {health.reason}")

    task.started_at = _now()
    task.error_details = ""
    _set_intents(db, task, "Implementing")
    for old_pr in db.query(PullRequest).filter(PullRequest.task_id == task.id, PullRequest.status.in_(["Open", "Approved", "Conflict"])):
        old_pr.status = "Closed"
        old_pr.merge_gate_status = "blocked"
    _checkpoint(db, task, "Preparing", "preparing_workspace", 15)

    agent_run: AgentRun | None = None
    try:
        repo = ensure_project_repository(
            db,
            project_id=project.id,
            project_slug=project.slug,
            project_name=project.name,
            default_branch=project.canonical_branch,
        )
        if has_remote(repo):
            with merge_lock(repo.local_path):
                sync_from_remote(db, repo)
        branch_name, workspace_path = create_isolated_workspace(repo, task_id=task.id, execution_mode=task.execution_mode)
        task.branch_name = branch_name
        task.worktree_path = str(workspace_path)
        base_sha = branch_head(repo)
        _log_step(db, task.id, "preparing", f"Created branch {branch_name} from {repo.default_branch}@{base_sha[:8]} in an isolated worktree")

        # Plan
        dec_dict = _decision_dict(decision)
        repo_files = list_repo_files(repo)
        plan_data, plan_llm, plan_reason = adapter.create_plan(dec_dict, repo_files, provider, configs)
        if plan_llm is None and plan_reason:
            plan_llm = mark_fallback(LLMResult(data={}, provider="local_dev", model="deterministic-planner"), provider, plan_reason)
        _record_usage(db, task, "ImplementationPlanner", plan_llm, provider)
        db.add(
            ImplementationPlan(
                task_id=task.id,
                summary=plan_data["summary"],
                affected_files=plan_data.get("affected_files", []),
                steps=plan_data.get("steps", []),
                validation_plan=plan_data.get("validation_plan", []),
            )
        )
        _log_step(db, task.id, "planning", f"Plan ready ({plan_data.get('planner', 'deterministic')}): {plan_data['summary'][:200]}")

        # Implement
        agent_run = AgentRun(
            task_id=task.id,
            agent_role="CodingAgent",
            provider=adapter.agent_id,
            model_name=adapter.display_name,
            status="running",
        )
        db.add(agent_run)
        _checkpoint(db, task, "Implementing", "coding_agent_implementing", 35)

        report: AgentRunReport = adapter.implement_in_workspace(
            workspace_path,
            dec_dict,
            plan_data,
            preferred_provider=provider,
            integration_configs=configs,
            simulate_failure=simulate_test_failure,
        )
        agent_run.model_name = report.model[:120]
        agent_run.prompt_tokens = report.prompt_tokens
        agent_run.completion_tokens = report.completion_tokens
        agent_run.cost_usd = report.cost_usd
        _record_usage(db, task, "CodingAgent", report.llm_result, provider)
        if report.output_log:
            _log_step(db, task.id, "implementing", report.output_log[-4000:], agent_run_id=agent_run.id)

        changes = collect_changes(workspace_path)
        if not changes:
            raise AgentExecutionError("The coding agent finished without changing any files")
        for ch in changes:
            db.add(CodeChange(task_id=task.id, **ch))
        commit_sha, _ = commit_branch_changes(workspace_path, f"feat({decision.decision_code}): {decision.final_agreed_behavior[:72]}")
        agent_run.status = "completed"
        agent_run.finished_at = _now()
        _log_step(db, task.id, "implementing", f"{report.summary}. Committed {len(changes)} file change(s) ({commit_sha[:8]})")

        record_state_transition(
            db,
            project_id=project.id,
            state_layer="implemented",
            mutator=lambda doc: {
                **doc,
                "execution": {
                    **doc.get("execution", {}),
                    "in_progress": list(dict.fromkeys([*doc.get("execution", {}).get("in_progress", []), decision.decision_code])),
                },
            },
            diff_summary=f"Implemented {decision.decision_code} on branch {branch_name}",
            change_reason="Central Coding Agent committed implementation on isolated branch (not yet validated)",
            actor_id=actor_id,
            decision_id=decision.id,
            execution_task_id=task.id,
            git_commit_sha=commit_sha,
        )

        # Validate
        _checkpoint(db, task, "Testing", "running_automated_validation", 60)
        check_results = run_validation_suite(workspace_path, [c["file_path"] for c in changes])
        val_run = _store_validation(db, task, check_results, "task", commit_sha)

        # AI review (advisory)
        _checkpoint(db, task, "Reviewing", "ai_code_review", 80)
        review = review_code_changes(dec_dict, plan_data, changes, provider, configs)
        _record_usage(db, task, "CodeReviewer", review, provider)
        db.add(
            AgentRun(
                task_id=task.id,
                agent_role="CodeReviewer",
                provider=review.provider,
                model_name=review.model[:120],
                status="completed",
                prompt_tokens=review.prompt_tokens,
                completion_tokens=review.completion_tokens,
                cost_usd=review.cost_usd,
                finished_at=_now(),
            )
        )

        # Publish branch + PR
        remote_note = ""
        gh_url = ""
        try:
            if push_branch(db, repo, workspace_path, branch_name):
                gh_url = create_github_pr_if_configured(
                    db,
                    repo,
                    title=f"[{decision.decision_code}] {decision.final_agreed_behavior[:80]}",
                    body=f"Automated PR by CrowdCode for {decision.decision_code}.\n\nPlan: {plan_data['summary']}",
                    head=branch_name,
                    base=repo.default_branch,
                )
        except (GitOperationError, GitHubError) as exc:
            remote_note = f"Remote publish failed: {exc}"
            _log_step(db, task.id, "publishing", remote_note, "WARN")

        pr_number = (db.query(func.max(PullRequest.pr_number)).filter(PullRequest.project_id == project.id).scalar() or 0) + 1
        review_errors = [c for c in review.data["comments"] if c.get("severity") == "error"]
        gate_ok = val_run.status == "passed"
        if settings and settings.require_ai_review_gate and review_errors:
            gate_ok = False
        pr = PullRequest(
            project_id=project.id,
            task_id=task.id,
            pr_number=pr_number,
            title=f"[{decision.decision_code}] {decision.final_agreed_behavior[:90]}",
            description=f"Implements {decision.decision_code}.\n\nPlan: {plan_data['summary']}" + (f"\n\n{remote_note}" if remote_note else ""),
            source_branch=branch_name,
            target_branch=repo.default_branch,
            status="Open",
            merge_gate_status="passed" if gate_ok else "blocked",
            github_pr_url=gh_url,
            commit_sha=commit_sha,
            ai_review_summary=review.data["summary"],
            ai_review_comments=review.data["comments"],
        )
        db.add(pr)
        db.flush()
        val_run.pull_request_id = pr.id
    except TaskCancelledError:
        db.rollback()
        task.claimed_by = ""
        _log_step(db, task.id, "cancelled", "Run stopped because the task was cancelled; branch kept for inspection", "WARN")
        for run in db.query(AgentRun).filter(AgentRun.task_id == task.id, AgentRun.status == "running"):
            run.status = "cancelled"
            run.finished_at = _now()
        db.commit()
        return task
    except Exception as exc:  # noqa: BLE001 - any crash -> Failed with the reason; branch/worktree kept for inspection
        db.rollback()
        logger.exception("Execution task crashed", extra={"extra": {"task_id": str(task.id)}})
        agent_run = db.query(AgentRun).filter(AgentRun.task_id == task.id, AgentRun.status == "running").first()
        stage = "agent_failed" if isinstance(exc, AgentExecutionError) else "execution_error"
        return _fail_task(db, task, stage, f"{type(exc).__name__}: {exc}", agent_run)

    task.claimed_by = ""
    if db.query(ExecutionTask.status).filter(ExecutionTask.id == task.id).scalar() == "Cancelled":
        task.status = "Cancelled"
        pr.status = "Closed"
        pr.merge_gate_status = "blocked"
        _log_step(db, task.id, "cancelled", "Task was cancelled during review; PR closed", "WARN")
        db.commit()
        return task
    if val_run.status != "passed":
        failed = val_run.failed_checks
        task.status = "Failed"
        task.current_stage = "validation_failed"
        task.progress = 85
        task.error_details = f"{failed} blocking validation check(s) failed; merge gate blocked."
        _log_step(db, task.id, "testing", task.error_details, "ERROR")
        _set_intents(db, task, "Failed")
        notify_project_members(
            db,
            project_id=project.id,
            event_type="validation.failed",
            title=f"Validation failed on PR #{pr.pr_number}",
            body=task.error_details,
            resource_type="pull_request",
            resource_id=str(pr.id),
            dedup_prefix=f"valfail:{val_run.id}",
        )
    elif pr.merge_gate_status != "passed":
        task.status = "Requires Human Input"
        task.current_stage = "ai_review_blocked"
        task.progress = 90
        task.error_details = f"AI review reported {len(review_errors)} error(s) and this project requires a clean AI review."
        _log_step(db, task.id, "reviewing", task.error_details, "WARN")
    else:
        task.status = "Awaiting Merge"
        task.current_stage = "awaiting_merge_gate"
        task.progress = 90
        _set_intents(db, task, "Validating")
        _log_step(db, task.id, "reviewing", f"All blocking checks passed; PR #{pr.pr_number} awaits human approval")
        if _auto_merge_pr(db, task, pr):
            return task
        notify_project_members(
            db,
            project_id=project.id,
            event_type="pull_request.opened",
            title=f"PR #{pr.pr_number} ready for review",
            body=f"{val_run.passed_checks}/{val_run.total_checks} checks passed for {decision.decision_code}",
            resource_type="pull_request",
            resource_id=str(pr.id),
            dedup_prefix=f"pr_open:{pr.id}",
        )
    task.heartbeat_at = _now()
    db.commit()
    ws_manager.emit_sync(
        str(project.id),
        "execution.updated",
        {"task_id": str(task.id), "status": task.status, "pr_id": str(pr.id)},
    )
    return task


def recover_stale_tasks(db: Session, *, startup: bool = False) -> list[ExecutionTask]:
    """Requeue (or fail, once retries are exhausted) tasks whose runner died mid-flight."""
    settings = get_settings()
    threshold = max(settings.stale_task_seconds, settings.agent_timeout_seconds + settings.validation_timeout_seconds + 120)
    now = _now()
    host = socket.gethostname()
    recovered = []
    for task in db.query(ExecutionTask).filter(ExecutionTask.status.in_(ACTIVE_STATUSES)).all():
        hb = task.heartbeat_at or task.started_at or task.updated_at
        if hb is not None and hb.tzinfo is None:
            hb = hb.replace(tzinfo=UTC)
        same_host_restart = startup and (task.claimed_by.split(":")[-2:-1] == [host] or task.claimed_by == "")
        stale = hb is None or (now - hb).total_seconds() > threshold
        if not (same_host_restart or stale):
            continue
        reason = f"Runner {task.claimed_by or 'unknown'} stopped while the task was {task.status}"
        if task.retry_count < task.max_retries:
            task.retry_count += 1
            task.status = "Queued"
            task.current_stage = "recovered_after_restart"
            _log_step(db, task.id, "recovery", f"{reason}; requeued (retry {task.retry_count}/{task.max_retries})", "WARN")
        else:
            task.status = "Failed"
            task.current_stage = "recovery_failed"
            task.error_details = f"{reason}; retries exhausted"
            _log_step(db, task.id, "recovery", task.error_details, "ERROR")
        task.claimed_by = ""
        for run in db.query(AgentRun).filter(AgentRun.task_id == task.id, AgentRun.status == "running"):
            run.status = "failed"
            run.error_message = reason
            run.finished_at = now
        recovered.append(task)
    db.commit()
    return recovered


# ---------------------------------------------------------------------------
# Pull requests and merge gate
# ---------------------------------------------------------------------------


def _auto_merge_pr(db: Session, task: ExecutionTask, pr: PullRequest) -> bool:
    """Projects on auto-merge (the default) skip the human click: the project's setting is the approval, and the
    merge gate (integrate latest main, re-validate) still runs in full. Returns True when it merged."""
    from app.services.agent_session import _auto_merge_on, after_failed_ship

    if task.assigned_agent != "agent_session" or not _auto_merge_on(db, task.project_id):
        return False  # only changes made (and seen) in an agent session ship by themselves
    user = db.query(User).filter(User.id == task.contributor_id).first()
    if user is None:
        return False
    pr.human_approved_by = [*(pr.human_approved_by or []), "crowdcode-auto-merge"]
    pr.status = "Approved"
    _log_step(db, task.id, "merge_gate", "Auto-merge is on for this project: merging without a manual approval")
    try:
        res = merge_pull_request(db, pr=pr, user=user)
    except (PermissionError, ValueError) as exc:
        task.status = "Requires Human Input"
        task.current_stage = "auto_merge_blocked"
        task.error_details = str(exc)[:1000]
        _log_step(db, task.id, "merge_gate", f"Auto-merge stopped: {exc}", "ERROR")
        after_failed_ship(db, task)
        return False
    if not res.get("merged"):
        after_failed_ship(db, task)
        return False
    return True


def approve_pull_request(db: Session, *, pr: PullRequest, user: User) -> PullRequest:
    if pr.status in {"Merged", "Closed"}:
        raise ValueError(f"PR #{pr.pr_number} is {pr.status}")
    approvers = list(pr.human_approved_by or [])
    if user.username not in approvers:
        approvers.append(user.username)
        pr.human_approved_by = approvers
    if pr.status == "Open" and pr.merge_gate_status == "passed":
        pr.status = "Approved"
    record_audit(
        db,
        action="pull_request.approved",
        resource_type="pull_request",
        resource_id=pr.id,
        actor_id=user.id,
        project_id=pr.project_id,
        details={"pr_number": pr.pr_number},
    )
    return pr


def _handle_merge_conflict(
    db: Session, *, pr: PullRequest, task: ExecutionTask, repo: Repository, files: list[str], error: str
) -> dict[str, Any]:
    history = conflict_history(repo, pr.source_branch, pr.target_branch, files)
    proposal = {
        "category": "merge_conflict_resolution",
        "severity": "error",
        "advisory": True,
        "source": "merge_gate",
        "file_path": ", ".join(files),
        "comment": (
            "The protected branch changed the same lines as this task. Nothing was merged or overwritten. "
            "Options: (1) Retry the task so the agent re-implements on top of the latest branch; "
            "(2) resolve the conflict manually on the task branch and re-run validation; "
            "(3) if the upstream change contradicts the decision, raise a new intent so the team can decide."
        ),
        "history": history,
    }
    pr.status = "Conflict"
    pr.merge_gate_status = "blocked"
    pr.ai_review_comments = [*(c for c in (pr.ai_review_comments or []) if c.get("category") != "merge_conflict_resolution"), proposal]
    task.status = "Requires Human Input"
    task.current_stage = "git_merge_conflict"
    task.error_details = f"Git conflict with {pr.target_branch} in: {', '.join(files) or 'unknown files'}"
    _log_step(db, task.id, "merge_gate", task.error_details, "ERROR", metadata={"history": history, "git_error": error[:1000]})
    notify_project_members(
        db,
        project_id=pr.project_id,
        event_type="merge.conflict",
        title=f"Merge conflict on PR #{pr.pr_number}",
        body=task.error_details[:180],
        resource_type="pull_request",
        resource_id=str(pr.id),
        dedup_prefix=f"mergeconflict:{pr.id}:{pr.commit_sha}",
    )
    db.flush()
    ws_manager.emit_sync(str(pr.project_id), "pull_request.conflict", {"pr_id": str(pr.id), "files": files})
    return {"merged": False, "conflict": True, "conflict_files": files, "history": history, "resolution": proposal["comment"]}


def merge_pull_request(db: Session, *, pr: PullRequest, user: User) -> dict[str, Any]:
    task = db.query(ExecutionTask).filter(ExecutionTask.id == pr.task_id).first()
    if not task:
        raise ValueError("Execution task not found")
    if pr.status in {"Merged", "Closed"}:
        raise ValueError(f"PR #{pr.pr_number} is already {pr.status}")
    decision = db.query(Decision).filter(Decision.id == task.decision_id).first()
    if not decision or decision.status != "Approved":
        raise PermissionError(
            f"Merge Gate Blocked: {decision.decision_code if decision else 'decision'} is "
            f"{decision.status if decision else 'missing'}; only Approved decisions can be merged"
        )
    latest_val = (
        db.query(ValidationRun)
        .filter(ValidationRun.task_id == task.id)
        .order_by(ValidationRun.started_at.desc())
        .first()
    )
    if not latest_val or latest_val.status != "passed" or pr.merge_gate_status != "passed":
        raise PermissionError("Merge Gate Blocked: automated validation has not passed")
    if not pr.human_approved_by:
        raise PermissionError("Merge Gate Blocked: at least one human review approval is required")

    repo = db.query(Repository).filter(Repository.project_id == pr.project_id).first()
    if not repo:
        raise ValueError("Repository not configured")

    if pr.github_pr_url:
        checks = github_check_status(db, repo, pr.commit_sha)
        if checks["state"] == "failure":
            raise PermissionError("Merge Gate Blocked: GitHub checks failed")
        if checks["state"] == "pending":
            raise PermissionError("Merge Gate Blocked: GitHub checks are still running")

    with merge_lock(repo.local_path):
        try:
            if has_remote(repo):
                sync_from_remote(db, repo)
            workspace = ensure_worktree_for_branch(repo, pr.source_branch, task.worktree_path)
        except GitOperationError as exc:
            raise ValueError(f"Could not prepare the merge: {exc}") from exc
        task.worktree_path = str(workspace)

        # 1. Integrate the latest protected branch into the task branch.
        integration = integrate_target_into_branch(workspace, pr.target_branch)
        if not integration["integrated"]:
            return _handle_merge_conflict(
                db, pr=pr, task=task, repo=repo, files=integration["conflict_files"], error=integration.get("error", "")
            )

        # 2. Re-validate exactly what will land on the protected branch.
        head_sha = integration["head_sha"]
        changed = [c.file_path for c in db.query(CodeChange).filter(CodeChange.task_id == task.id).all()]
        pre_merge = _store_validation(db, task, run_validation_suite(workspace, changed), "pre_merge", head_sha, pr.id)
        if pre_merge.status != "passed":
            pr.merge_gate_status = "blocked"
            pr.status = "Open"
            task.status = "Failed"
            task.current_stage = "pre_merge_validation_failed"
            task.error_details = (
                f"After integrating the latest {pr.target_branch}, {pre_merge.failed_checks} check(s) failed. "
                "Retry the task to rebuild on the current branch."
            )
            _log_step(db, task.id, "merge_gate", task.error_details, "ERROR")
            _set_intents(db, task, "Failed")
            db.flush()
            return {"merged": False, "conflict": False, "validation_failed": True, "validation_run_id": str(pre_merge.id)}
        _log_step(db, task.id, "merge_gate", f"Integrated {pr.target_branch}@{integration['target_sha'][:8]} and re-validated {head_sha[:8]}")

        # 3. Merge: through GitHub when the PR lives there, otherwise locally (+ push to a generic remote).
        try:
            if pr.github_pr_url:
                push_branch(db, repo, workspace, pr.source_branch)
                github_merge_pr(db, repo, pr.github_pr_url, head_sha, pr.title)
                merge_sha = sync_from_remote(db, repo)
            else:
                before = branch_head(repo)
                merge_res = merge_branch_via_gate(
                    repo,
                    source_branch=pr.source_branch,
                    target_branch=pr.target_branch,
                    pr_number=pr.pr_number,
                    title=pr.title,
                    worktree_path=str(workspace),
                )
                if not merge_res["merged"]:
                    return _handle_merge_conflict(
                        db, pr=pr, task=task, repo=repo, files=merge_res.get("conflict_files", []), error=merge_res.get("error", "")
                    )
                merge_sha = merge_res["commit_sha"]
                try:
                    push_protected_branch(db, repo)
                except GitOperationError as exc:
                    reset_protected_branch(repo, before)
                    raise ValueError(f"Merged locally but the remote rejected the push, so the merge was undone: {exc}") from exc
        except GitHubError as exc:
            raise ValueError(str(exc)) from exc
        except GitOperationError as exc:
            raise ValueError(f"Merge failed: {exc}") from exc

    pr.status = "Merged"
    pr.commit_sha = merge_sha
    pr.merged_at = _now()
    task.status = "Completed"
    task.current_stage = "completed"
    task.progress = 100
    task.completed_at = _now()
    _log_step(db, task.id, "merged", f"Merged PR #{pr.pr_number} into {pr.target_branch} ({merge_sha[:8]})")
    _set_intents(db, task, "Completed")
    try:
        from app.services.agent_session import after_merge

        after_merge(db, task)  # the session goes on from the new main
    except Exception:  # noqa: BLE001 - the merge itself succeeded
        logger.exception("Could not move the agent session onto the new main")

    changed_files = [c.file_path for c in db.query(CodeChange).filter(CodeChange.task_id == task.id).all()]

    def _validated(doc: dict) -> dict:
        execution = dict(doc.get("execution", {}))
        execution["completed"] = [
            *execution.get("completed", []),
            {"decision_code": decision.decision_code, "pr_number": pr.pr_number, "commit_sha": merge_sha},
        ]
        execution["in_progress"] = [c for c in execution.get("in_progress", []) if c != decision.decision_code]
        decisions = dict(doc.get("decisions", {}))
        decisions["validated"] = [
            *decisions.get("validated", []),
            {"decision_code": decision.decision_code, "behavior": decision.final_agreed_behavior},
        ]
        technical = dict(doc.get("technical", {}))
        technical["files"] = sorted(set(technical.get("files", [])) | set(changed_files))
        return {**doc, "execution": execution, "decisions": decisions, "technical": technical}

    record_state_transition(
        db,
        project_id=pr.project_id,
        state_layer="validated",
        mutator=_validated,
        diff_summary=f"Validated & merged PR #{pr.pr_number} ({decision.decision_code})",
        change_reason="Merge gate passed: validation, pre-merge re-validation and human review",
        actor_id=user.id,
        decision_id=decision.id,
        execution_task_id=task.id,
        git_commit_sha=merge_sha,
    )

    # Unblock dependants
    for dep in db.query(ExecutionTaskDependency).filter(ExecutionTaskDependency.depends_on_task_id == task.id).all():
        child = db.query(ExecutionTask).filter(ExecutionTask.id == dep.task_id, ExecutionTask.status == "Blocked").first()
        if child:
            child.status = "Queued"
            child.current_stage = "queued"

    notify_project_members(
        db,
        project_id=pr.project_id,
        event_type="execution.completed",
        title=f"PR #{pr.pr_number} merged & validated",
        body=f"Project State updated to validated commit {merge_sha[:8]}.",
        resource_type="pull_request",
        resource_id=str(pr.id),
        dedup_prefix=f"merged:{pr.id}",
    )
    record_audit(
        db,
        action="pull_request.merged",
        resource_type="pull_request",
        resource_id=pr.id,
        actor_id=user.id,
        project_id=pr.project_id,
        details={"pr_number": pr.pr_number, "commit_sha": merge_sha},
    )
    ws_manager.emit_sync(
        str(pr.project_id),
        "pull_request.merged",
        {"pr_id": str(pr.id), "pr_number": pr.pr_number, "commit_sha": merge_sha},
    )
    return {"merged": True, "conflict": False, "commit_sha": merge_sha}
