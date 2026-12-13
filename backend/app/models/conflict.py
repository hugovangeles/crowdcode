import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import JSONType, UUIDPrimaryKeyMixin, utcnow


class Conflict(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "conflicts"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    conflict_code: Mapped[str] = mapped_column(String(32), index=True, nullable=False)  # e.g., CONFLICT #001
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    topic: Mapped[str] = mapped_column(String(200), nullable=False)
    conflict_category: Mapped[str] = mapped_column(String(80), nullable=False)
    severity: Mapped[str] = mapped_column(String(32), default="High", nullable=False)  # Critical|High|Medium|Low|Informational
    status: Mapped[str] = mapped_column(String(40), default="Open", index=True, nullable=False)  # Open|In Discussion|Needs Clarification|Resolved|Dismissed|Deferred
    affected_modules: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # Shift-left stage at which the conflict was caught: L0 draft, L1 intent submit, L2 footprint,
    # L3 plan, L4 executing, L5 merge. Needed to measure the shift-left ratio.
    detected_stage: Mapped[str] = mapped_column(String(8), default="L1", index=True, nullable=False)
    detected_by: Mapped[str] = mapped_column(String(80), default="", nullable=False)  # agent id

    intent_links: Mapped[list["ConflictIntent"]] = relationship(back_populates="conflict", cascade="all, delete-orphan")
    analyses: Mapped[list["ConflictAnalysis"]] = relationship(back_populates="conflict", cascade="all, delete-orphan")
    room: Mapped["DiscussionRoom | None"] = relationship(
        back_populates="conflict", uselist=False, cascade="all, delete-orphan"
    )


class ConflictIntent(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "conflict_intents"
    __table_args__ = (UniqueConstraint("conflict_id", "intent_id", name="uq_conflict_intent"),)

    conflict_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conflicts.id", ondelete="CASCADE"), index=True)
    intent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("intents.id", ondelete="CASCADE"), index=True)
    role_in_conflict: Mapped[str] = mapped_column(String(80), default="stakeholder_position", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    conflict: Mapped["Conflict"] = relationship(back_populates="intent_links")


class ConflictAnalysis(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "conflict_analyses"

    conflict_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conflicts.id", ondelete="CASCADE"), index=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    actual_disagreement: Mapped[str] = mapped_column(Text, default="", nullable=False)
    factual_vs_preference: Mapped[str] = mapped_column(Text, default="", nullable=False)
    hidden_assumptions: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    potential_consequences: Mapped[str] = mapped_column(Text, default="", nullable=False)
    recommended_resolution: Mapped[str] = mapped_column(Text, default="", nullable=False)
    confidence_score: Mapped[float] = mapped_column(Float, default=0.88, nullable=False)
    evidence: Mapped[list[dict]] = mapped_column(JSONType, default=list, nullable=False)
    provider_used: Mapped[str] = mapped_column(String(64), default="local_dev", nullable=False)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    conflict_type: Mapped[str] = mapped_column(String(40), default="business_logic", nullable=False)
    missing_information: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    recommended_next_step: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Non-empty when an external provider was requested but the deterministic analyzer answered.
    fallback_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    conflict: Mapped["Conflict"] = relationship(back_populates="analyses")


class DiscussionRoom(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "discussion_rooms"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    conflict_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conflicts.id", ondelete="SET NULL"), unique=True, nullable=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="Active", nullable=False)  # Active|Closed|Deferred
    ai_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    meeting_recommendation: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    closed_reason: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    closed_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    conflict: Mapped["Conflict | None"] = relationship(back_populates="room")
    messages: Mapped[list["DiscussionMessage"]] = relationship(back_populates="room", cascade="all, delete-orphan")
    participants: Mapped[list["DiscussionParticipant"]] = relationship(
        back_populates="room", cascade="all, delete-orphan"
    )


class DiscussionMessage(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "discussion_messages"

    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("discussion_rooms.id", ondelete="CASCADE"), index=True)
    sender_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    sender_type: Mapped[str] = mapped_column(String(32), default="human", nullable=False)  # human | ai_facilitator | system
    message_type: Mapped[str] = mapped_column(String(40), default="comment", nullable=False)  # comment|clarification|summary|proposal|poll
    content: Mapped[str] = mapped_column(Text, nullable=False)
    mentions: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    reactions: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    attachments: Mapped[list[dict]] = mapped_column(JSONType, default=list, nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("discussion_messages.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    room: Mapped["DiscussionRoom"] = relationship(back_populates="messages")


class DiscussionParticipant(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "discussion_participants"
    __table_args__ = (UniqueConstraint("room_id", "user_id", name="uq_room_user"),)

    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("discussion_rooms.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role_label: Mapped[str] = mapped_column(String(64), default="contributor", nullable=False)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    room: Mapped["DiscussionRoom"] = relationship(back_populates="participants")


class ReversalEvent(Base, UUIDPrimaryKeyMixin):
    """One person undoing a teammate's *merged* change (A makes the font bigger, B makes it smaller).

    Events that undo each other form a chain (``chain_id``): A -> B -> A is one chain with two steps. The first step
    only notifies; a second step inside the window stops auto-merge and opens a direction conflict for everyone in
    the chain. Chains also feed the "thrash hotspots" metric.
    """

    __tablename__ = "reversal_events"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    chain_id: Mapped[uuid.UUID] = mapped_column(index=True, nullable=False)
    step: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    topic: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    reversed_intent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("intents.id", ondelete="SET NULL"), index=True, nullable=True)
    reverser_intent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("intents.id", ondelete="SET NULL"), index=True, nullable=True)
    reversed_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reverser_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reversed_request: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reverser_request: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    conflict_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("conflicts.id", ondelete="SET NULL"), index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True, nullable=False)
