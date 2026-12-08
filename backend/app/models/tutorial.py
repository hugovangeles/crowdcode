import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import JSONType, TimestampMixin, UUIDPrimaryKeyMixin


class TutorialSession(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One guided walkthrough: a sandbox project where simulated teammates act alongside the learner."""

    __tablename__ = "tutorial_sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True, unique=True)
    step_key: Mapped[str] = mapped_column(String(40), default="welcome", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)  # active | completed | dismissed
    state: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    messages: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
