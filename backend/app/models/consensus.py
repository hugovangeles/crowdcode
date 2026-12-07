import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import JSONType, TimestampMixin, UUIDPrimaryKeyMixin, utcnow


class ResolutionProposal(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "resolution_proposals"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    conflict_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("conflicts.id", ondelete="SET NULL"), index=True, nullable=True)
    room_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("discussion_rooms.id", ondelete="SET NULL"), nullable=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    problem_summary: Mapped[str] = mapped_column(Text, nullable=False)
    selected_option_key: Mapped[str] = mapped_column(String(16), default="C", nullable=False)
    recommended_option_key: Mapped[str] = mapped_column(String(16), default="C", nullable=False)
    reasoning: Mapped[str] = mapped_column(Text, default="", nullable=False)
    technical_implications: Mapped[str] = mapped_column(Text, default="", nullable=False)
    business_implications: Mapped[str] = mapped_column(Text, default="", nullable=False)
    risks: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    acceptance_criteria: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    required_approvals: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    # Draft|Proposed|Under Discussion|Awaiting Approval|Approved|Rejected|Superseded|Deferred
    status: Mapped[str] = mapped_column(String(40), default="Awaiting Approval", index=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    options: Mapped[list["ProposalOption"]] = relationship(back_populates="proposal", cascade="all, delete-orphan")
    approvals: Mapped[list["DecisionApproval"]] = relationship(back_populates="proposal", cascade="all, delete-orphan")


class ProposalOption(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "proposal_options"

    proposal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("resolution_proposals.id", ondelete="CASCADE"), index=True)
    option_key: Mapped[str] = mapped_column(String(16), nullable=False)  # A, B, C, D
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    architecture_impact: Mapped[str] = mapped_column(Text, default="", nullable=False)
    pros: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    cons: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    trade_offs: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_recommended: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    proposal: Mapped["ResolutionProposal"] = relationship(back_populates="options")


class DecisionApproval(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "decision_approvals"
    __table_args__ = (UniqueConstraint("proposal_id", "user_id", "proposal_version", name="uq_proposal_user_ver"),)

    proposal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("resolution_proposals.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    proposal_version: Mapped[int] = mapped_column(Integer, nullable=False)
    decision_choice: Mapped[str] = mapped_column(String(24), nullable=False)  # approve | reject | defer
    selected_option_key: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    role_at_approval: Mapped[str] = mapped_column(String(120), default="developer", nullable=False)
    comment: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    proposal: Mapped["ResolutionProposal"] = relationship(back_populates="approvals")


class Decision(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "decisions"
    __table_args__ = (
        # Concurrent final approvals must not create two Decision Records for one proposal version.
        UniqueConstraint("proposal_id", "version", name="uq_decision_proposal_version"),
        UniqueConstraint("project_id", "decision_code", name="uq_decision_project_code"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    proposal_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("resolution_proposals.id", ondelete="SET NULL"), nullable=True)
    decision_code: Mapped[str] = mapped_column(String(32), index=True, nullable=False)  # DEC-001
    conflict_ids: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    related_intent_ids: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    final_agreed_behavior: Mapped[str] = mapped_column(Text, nullable=False)
    rejected_alternatives: Mapped[list[dict]] = mapped_column(JSONType, default=list, nullable=False)
    reasons: Mapped[str] = mapped_column(Text, default="", nullable=False)
    risks_accepted: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    approvers: Mapped[list[dict]] = mapped_column(JSONType, default=list, nullable=False)
    acceptance_criteria: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    project_state_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="Approved", index=True, nullable=False)  # Approved|Superseded|Deferred
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    supersedes_decision_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("decisions.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
