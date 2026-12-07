import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import JSONType, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin, utcnow


class Intent(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "intents"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    contributor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    original_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    intent_category: Mapped[str] = mapped_column(String(80), default="Feature Modification", nullable=False)
    business_goal: Mapped[str] = mapped_column(Text, default="", nullable=False)
    desired_behavior: Mapped[str] = mapped_column(Text, default="", nullable=False)
    affected_modules: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    affected_entities: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    affected_apis: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    data_requirements: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    performance_constraints: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    security_constraints: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    dependencies: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    acceptance_criteria: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    priority: Mapped[str] = mapped_column(String(32), default="medium", nullable=False)
    deadline: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    attachments: Mapped[list[dict]] = mapped_column(JSONType, default=list, nullable=False)
    discussion_context: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Draft -> Submitted -> Analyzing -> Ready / Conflict Detected -> Discussion -> Approved / Rejected -> Queued -> Implementing -> Validating -> Completed / Failed
    status: Mapped[str] = mapped_column(String(40), default="Submitted", index=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    versions: Mapped[list["IntentVersion"]] = relationship(back_populates="intent", cascade="all, delete-orphan")
    impacts: Mapped[list["IntentImpact"]] = relationship(back_populates="intent", cascade="all, delete-orphan")


class IntentVersion(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "intent_versions"

    intent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("intents.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    prompt_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    structured_snapshot: Mapped[dict] = mapped_column(JSONType, nullable=False)
    change_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    edited_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    intent: Mapped["Intent"] = relationship(back_populates="versions")


class IntentDependency(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "intent_dependencies"

    intent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("intents.id", ondelete="CASCADE"), index=True)
    depends_on_intent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("intents.id", ondelete="CASCADE"), index=True)
    dependency_type: Mapped[str] = mapped_column(String(50), default="requires", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class IntentImpact(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "intent_impacts"

    intent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("intents.id", ondelete="CASCADE"), index=True)
    affected_features: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    affected_modules: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    potential_files: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    related_apis: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    database_impact: Mapped[str] = mapped_column(Text, default="", nullable=False)
    security_impact: Mapped[str] = mapped_column(Text, default="", nullable=False)
    performance_impact: Mapped[str] = mapped_column(Text, default="", nullable=False)
    risk_level: Mapped[str] = mapped_column(String(32), default="medium", nullable=False)
    complexity: Mapped[str] = mapped_column(String(32), default="medium", nullable=False)
    confidence_score: Mapped[float] = mapped_column(Float, default=0.85, nullable=False)
    missing_information: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    recommended_next_step: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    intent: Mapped["Intent"] = relationship(back_populates="impacts")
