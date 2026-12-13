"""reversal events: ping-pong (direction) conflicts and thrash hotspots

Revision ID: a1d4c9e7b2f6
Revises: b4e6d2a8c1f9
Create Date: 2026-12-13 22:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a1d4c9e7b2f6"
down_revision: Union[str, None] = "b4e6d2a8c1f9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "reversal_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("chain_id", sa.Uuid(), nullable=False),
        sa.Column("step", sa.Integer(), nullable=False),
        sa.Column("topic", sa.String(length=300), nullable=False),
        sa.Column("reversed_intent_id", sa.Uuid(), nullable=True),
        sa.Column("reverser_intent_id", sa.Uuid(), nullable=True),
        sa.Column("reversed_user_id", sa.Uuid(), nullable=True),
        sa.Column("reverser_user_id", sa.Uuid(), nullable=True),
        sa.Column("reversed_request", sa.Text(), nullable=False),
        sa.Column("reverser_request", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("conflict_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reversed_intent_id"], ["intents.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reverser_intent_id"], ["intents.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reversed_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reverser_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["conflict_id"], ["conflicts.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    for col in ("project_id", "chain_id", "reversed_intent_id", "reverser_intent_id", "conflict_id", "created_at"):
        op.create_index(f"ix_reversal_events_{col}", "reversal_events", [col])


def downgrade() -> None:
    op.drop_table("reversal_events")
