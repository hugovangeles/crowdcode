import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import JSONType, TimestampMixin, UUIDPrimaryKeyMixin, utcnow


class Repository(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "repositories"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(50), default="local_git", nullable=False)  # local_git | github
    repo_name: Mapped[str] = mapped_column(String(200), nullable=False)
    remote_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    local_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    default_branch: Mapped[str] = mapped_column(String(100), default="main", nullable=False)
    protected_branches: Mapped[list[str]] = mapped_column(JSONType, default=lambda: ["main"], nullable=False)
    is_connected: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    connections: Mapped[list["RepositoryConnection"]] = relationship(
        back_populates="repository", cascade="all, delete-orphan"
    )


class RepositoryConnection(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "repository_connections"

    repository_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    auth_type: Mapped[str] = mapped_column(String(50), default="pat", nullable=False)
    access_token_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    webhook_secret_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(50), default="connected", nullable=False)

    repository: Mapped["Repository"] = relationship(back_populates="connections")
