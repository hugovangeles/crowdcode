import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import JSONType, UUIDPrimaryKeyMixin, utcnow


def default_state_doc() -> dict:
    return {
        "architecture": {
            "overview": "Modular software system managed via CrowdCode",
            "components": [],
            "module_boundaries": [],
            "data_flows": [],
        },
        "functional": {
            "features": [],
            "business_rules": [],
            "workflows": [],
            "acceptance_criteria": [],
        },
        "technical": {
            "api_contracts": [],
            "data_models": [],
            "technology_stack": [],
            "configuration": {},
        },
        "constraints": {
            "security": [],
            "performance": [],
            "compatibility": [],
            "operational": [],
        },
        "execution": {
            "approved_changes": [],
            "in_progress": [],
            "completed": [],
            "failed": [],
        },
        "decisions": {
            "active": [],
            "superseded": [],
            "deferred": [],
        },
    }


class ProjectState(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "project_states"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), unique=True)
    current_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    proposed_state: Mapped[dict] = mapped_column(JSONType, default=default_state_doc, nullable=False)
    approved_target_state: Mapped[dict] = mapped_column(JSONType, default=default_state_doc, nullable=False)
    implemented_state: Mapped[dict] = mapped_column(JSONType, default=default_state_doc, nullable=False)
    validated_state: Mapped[dict] = mapped_column(JSONType, default=default_state_doc, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class ProjectStateVersion(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "project_state_versions"
    __table_args__ = (UniqueConstraint("project_state_id", "version", name="uq_state_version"),)

    project_state_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("project_states.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    state_layer: Mapped[str] = mapped_column(String(40), nullable=False)  # proposed|approved_target|implemented|validated
    snapshot: Mapped[dict] = mapped_column(JSONType, nullable=False)
    diff_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    change_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    decision_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("decisions.id", ondelete="SET NULL"), nullable=True)
    execution_task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("execution_tasks.id", ondelete="SET NULL"), nullable=True
    )
    git_commit_sha: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
