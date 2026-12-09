import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import get_settings
from app.core.database import Base
from app.models.base import JSONType, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin, utcnow


class Organization(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), unique=True, index=True, nullable=False)
    billing_tier: Mapped[str] = mapped_column(String(50), default="enterprise_dev", nullable=False)

    members: Mapped[list["OrganizationMember"]] = relationship(back_populates="organization", cascade="all, delete-orphan")
    projects: Mapped[list["Project"]] = relationship(back_populates="organization", cascade="all, delete-orphan")


class User(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)
    avatar_color: Mapped[str] = mapped_column(String(32), default="#3b82f6", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # {"muted_event_types": ["discussion.message", ...]}. Critical events cannot be muted.
    notification_preferences: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)

    org_memberships: Mapped[list["OrganizationMember"]] = relationship(back_populates="user")
    project_memberships: Mapped[list["ProjectMember"]] = relationship(back_populates="user")


class OrganizationMember(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "organization_members"
    __table_args__ = (UniqueConstraint("organization_id", "user_id", name="uq_org_user"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(64), default="developer", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    organization: Mapped["Organization"] = relationship(back_populates="members")
    user: Mapped["User"] = relationship(back_populates="org_memberships")


class Project(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("organization_id", "slug", name="uq_org_project_slug"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="active", nullable=False)
    canonical_branch: Mapped[str] = mapped_column(String(100), default="main", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    organization: Mapped["Organization"] = relationship(back_populates="projects")
    members: Mapped[list["ProjectMember"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    settings: Mapped["ProjectSettings | None"] = relationship(
        back_populates="project", uselist=False, cascade="all, delete-orphan"
    )


class ProjectMember(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "project_members"
    __table_args__ = (UniqueConstraint("project_id", "user_id", name="uq_project_user"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # Supports multiple roles per user: ["project_admin", "product_owner", "developer", "observer"]
    roles: Mapped[list[str]] = mapped_column(JSONType, default=lambda: ["developer"], nullable=False)

    project: Mapped["Project"] = relationship(back_populates="members")
    user: Mapped["User"] = relationship(back_populates="project_memberships")


class ProjectSettings(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "project_settings"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), unique=True)
    execution_mode: Mapped[str] = mapped_column(String(40), default="strict_sequential", nullable=False)
    queue_scheduling: Mapped[str] = mapped_column(String(40), default="priority", nullable=False)
    approval_policy: Mapped[dict] = mapped_column(
        JSONType,
        default=lambda: {
            "mode": "stakeholder_and_role",
            "required_roles": ["product_owner"],
            "require_all_conflict_stakeholders": True,
            "min_approvals": 2,
            "security_extra_role": "project_admin",
        },
        nullable=False,
    )
    auto_analyze: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    require_ai_review_gate: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Agent-session changes ship by themselves: each finished turn that passes validation and the merge gate is
    # merged into the protected branch with no hand-off or human approval. Off = hand off + approvals as before.
    auto_merge: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # New projects follow DEFAULT_LLM_PROVIDER / DEFAULT_CODING_AGENT ("auto" picks opencode when it is set up).
    preferred_llm_provider: Mapped[str] = mapped_column(String(64), default=lambda: get_settings().default_llm_provider, nullable=False)
    preferred_coding_agent: Mapped[str] = mapped_column(
        String(64), default=lambda: get_settings().default_coding_agent, nullable=False
    )
    # strict (recall first) | balanced | quiet (precision first)
    conflict_sensitivity: Mapped[str] = mapped_column(String(16), default="balanced", nullable=False)
    ai_budget_per_intent_ntd: Mapped[float] = mapped_column(Float, default=100.0, nullable=False)
    usd_to_ntd_rate: Mapped[float] = mapped_column(Float, default=32.0, nullable=False)
    # Markdown rules injected into every agent's context and synced to the repo as AGENTS.md.
    project_rule: Mapped[str] = mapped_column(Text, default="", nullable=False)
    project_rule_synced_sha: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    # Per-project agent overrides: {agent_id: {model, system, steps, disabled, permissions}}
    agent_overrides: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    project: Mapped["Project"] = relationship(back_populates="settings")
