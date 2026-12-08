"""tutorial sessions: guided walkthrough with simulated teammates

Revision ID: c4d1a7e2b9f3
Revises: b7c2e91d4f10
Create Date: 2026-12-08 22:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c4d1a7e2b9f3"
down_revision: Union[str, None] = "b7c2e91d4f10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "tutorial_sessions",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("step_key", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("messages", sa.JSON(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id"),
    )
    op.create_index("ix_tutorial_sessions_user_id", "tutorial_sessions", ["user_id"])
    op.create_index("ix_tutorial_sessions_project_id", "tutorial_sessions", ["project_id"])


def downgrade() -> None:
    op.drop_index("ix_tutorial_sessions_project_id", table_name="tutorial_sessions")
    op.drop_index("ix_tutorial_sessions_user_id", table_name="tutorial_sessions")
    op.drop_table("tutorial_sessions")
