import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import JSONType, TimestampMixin, UUIDPrimaryKeyMixin, utcnow


class ExecutionTask(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "execution_tasks"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    decision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("decisions.id", ondelete="CASCADE"), index=True)
    source_intent_ids: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    contributor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=50, nullable=False)  # higher = runs sooner
    assigned_agent: Mapped[str] = mapped_column(String(80), default="local_workspace_agent", nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(40), default="strict_sequential", nullable=False)
    # Pending|Ready|Queued|Preparing|Implementing|Testing|Reviewing|Awaiting Merge|Merged|Completed|Blocked|Failed|Cancelled|Paused|Requires Human Input
    status: Mapped[str] = mapped_column(String(40), default="Queued", index=True, nullable=False)
    current_stage: Mapped[str] = mapped_column(String(80), default="queued", nullable=False)
    progress: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    branch_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    worktree_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(120), unique=True, index=True, nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_retries: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    error_details: Mapped[str] = mapped_column(Text, default="", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # Set by the process that claimed the task; used for crash recovery of stale tasks.
    claimed_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    agent_runs: Mapped[list["AgentRun"]] = relationship(back_populates="task", cascade="all, delete-orphan")
    logs: Mapped[list["AgentLog"]] = relationship(back_populates="task", cascade="all, delete-orphan")
    plans: Mapped[list["ImplementationPlan"]] = relationship(back_populates="task", cascade="all, delete-orphan")
    code_changes: Mapped[list["CodeChange"]] = relationship(back_populates="task", cascade="all, delete-orphan")
    pull_requests: Mapped[list["PullRequest"]] = relationship(back_populates="task", cascade="all, delete-orphan")
    validation_runs: Mapped[list["ValidationRun"]] = relationship(back_populates="task", cascade="all, delete-orphan")


class ExecutionTaskDependency(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "execution_task_dependencies"
    __table_args__ = (UniqueConstraint("task_id", "depends_on_task_id", name="uq_task_dep"),)

    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("execution_tasks.id", ondelete="CASCADE"), index=True)
    depends_on_task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("execution_tasks.id", ondelete="CASCADE"), index=True)


class AgentRun(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "agent_runs"

    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("execution_tasks.id", ondelete="CASCADE"), index=True)
    agent_role: Mapped[str] = mapped_column(String(80), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), default="local_dev", nullable=False)
    model_name: Mapped[str] = mapped_column(String(120), default="local-heuristic-v1", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="running", nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)

    task: Mapped["ExecutionTask"] = relationship(back_populates="agent_runs")


class AgentLog(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "agent_logs"

    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("execution_tasks.id", ondelete="CASCADE"), index=True)
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True)
    level: Mapped[str] = mapped_column(String(20), default="INFO", nullable=False)
    stage: Mapped[str] = mapped_column(String(64), default="execution", nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    task: Mapped["ExecutionTask"] = relationship(back_populates="logs")


class ImplementationPlan(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "implementation_plans"

    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("execution_tasks.id", ondelete="CASCADE"), index=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    affected_files: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    steps: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    validation_plan: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    task: Mapped["ExecutionTask"] = relationship(back_populates="plans")


class CodeChange(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "code_changes"

    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("execution_tasks.id", ondelete="CASCADE"), index=True)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    change_type: Mapped[str] = mapped_column(String(24), default="modified", nullable=False)  # added|modified|deleted
    diff_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    lines_added: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    lines_removed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    task: Mapped["ExecutionTask"] = relationship(back_populates="code_changes")


class PullRequest(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "pull_requests"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("execution_tasks.id", ondelete="CASCADE"), index=True)
    pr_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source_branch: Mapped[str] = mapped_column(String(200), nullable=False)
    target_branch: Mapped[str] = mapped_column(String(200), default="main", nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="Open", index=True, nullable=False)  # Open|Approved|Merged|Closed|Conflict
    merge_gate_status: Mapped[str] = mapped_column(String(40), default="pending", nullable=False)  # pending|passed|blocked
    github_pr_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    commit_sha: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    ai_review_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ai_review_comments: Mapped[list[dict]] = mapped_column(JSONType, default=list, nullable=False)
    human_approved_by: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    merged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    task: Mapped["ExecutionTask"] = relationship(back_populates="pull_requests")


class ValidationRun(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "validation_runs"

    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("execution_tasks.id", ondelete="CASCADE"), index=True)
    pull_request_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pull_requests.id", ondelete="SET NULL"), nullable=True)
    # task = validation on the task branch; pre_merge = re-run after integrating the latest target branch
    run_type: Mapped[str] = mapped_column(String(32), default="task", nullable=False)
    target_commit_sha: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="running", nullable=False)  # running|passed|failed
    total_checks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    passed_checks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_checks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    task: Mapped["ExecutionTask"] = relationship(back_populates="validation_runs")
    results: Mapped[list["ValidationResult"]] = relationship(back_populates="validation_run", cascade="all, delete-orphan")


class ValidationResult(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "validation_results"

    validation_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("validation_runs.id", ondelete="CASCADE"), index=True)
    check_type: Mapped[str] = mapped_column(String(50), nullable=False)  # unit_test|integration_test|lint|security|typecheck
    check_name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)  # passed|failed|skipped
    output: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_blocking: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    validation_run: Mapped["ValidationRun"] = relationship(back_populates="results")
