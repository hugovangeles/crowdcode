"""Conversational agent sessions (opencode-style) and the live claim table they feed.

An :class:`AgentSession` is a multi-turn conversation with the coding agent. It owns its own git worktree and
branch, so the agent edits real files while the person watches, and it is tied to exactly one Intent: the first
message of a session is the intent's prompt, so L0/L1/L2 run before any code is written.

:class:`WorkClaim` is the L3 claim table: one row per (session, file) holding which lines and functions the
session has actually changed so far. Claim Guard (L4) checks it before every write; the Drift Watcher re-reads
it, other sessions' claims, the intent footprints and the protected branch to raise realtime alerts.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import JSONType, TimestampMixin, UUIDPrimaryKeyMixin, utcnow


class AgentSession(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "agent_sessions"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    intent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("intents.id", ondelete="SET NULL"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(300), default="New session", nullable=False)
    # active -> handed_off (changes handed to the merge pipeline) | closed
    status: Mapped[str] = mapped_column(String(20), default="active", index=True, nullable=False)
    agent_id: Mapped[str] = mapped_column(String(80), default="build", nullable=False)
    branch_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    worktree_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    base_sha: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    # Current realtime alerts (recomputed by Claim Guard / Drift Watcher) and their fingerprint.
    alerts: Mapped[list[dict]] = mapped_column(JSONType, default=list, nullable=False)
    alert_digest: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    # Paths the person explicitly allowed despite a Claim Guard block.
    overrides: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    patch_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    handoff: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    last_provider: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    # Model the person picked for this session ("openai:gpt-…", "anthropic:claude-…" or opencode "provider/model");
    # empty = the project's default.
    model_ref: Mapped[str] = mapped_column(String(200), default="", server_default="", nullable=False)
    # Session id inside the opencode engine that runs this conversation ("" = built-in runtime).
    engine_session_id: Mapped[str] = mapped_column(String(120), default="", server_default="", nullable=False)
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class SessionMessage(Base, UUIDPrimaryKeyMixin):
    """One entry of a session transcript.

    ``role`` is ``user`` / ``assistant`` (sent to the model, Messages-API block format) or ``event`` (CrowdCode
    notices such as conflict alerts: shown in the UI and folded into the next user turn as operator context).
    """

    __tablename__ = "session_messages"

    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_sessions.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    blocks: Mapped[list[dict]] = mapped_column(JSONType, default=list, nullable=False)
    meta: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class WorkClaim(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "work_claims"
    __table_args__ = (UniqueConstraint("session_id", "path", name="uq_claim_session_path"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_sessions.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    intent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("intents.id", ondelete="SET NULL"), nullable=True)
    path: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    ranges: Mapped[list[list[int]]] = mapped_column(JSONType, default=list, nullable=False)  # [[start, end]] in base-file lines
    symbols: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    lines_added: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    lines_removed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    base_sha: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
