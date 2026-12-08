"""shift-left: conflict detected_stage, intent footprints, project rule / sensitivity / budget settings

Revision ID: b7c2e91d4f10
Revises: 6a567c1e3227
Create Date: 2026-12-08 14:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b7c2e91d4f10"
down_revision: Union[str, None] = "6a567c1e3227"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("conflicts") as batch:
        batch.add_column(sa.Column("detected_stage", sa.String(length=8), nullable=False, server_default="L1"))
        batch.add_column(sa.Column("detected_by", sa.String(length=80), nullable=False, server_default=""))
        batch.create_index("ix_conflicts_detected_stage", ["detected_stage"])

    with op.batch_alter_table("project_settings") as batch:
        batch.add_column(sa.Column("conflict_sensitivity", sa.String(length=16), nullable=False, server_default="balanced"))
        batch.add_column(sa.Column("ai_budget_per_intent_ntd", sa.Float(), nullable=False, server_default="100"))
        batch.add_column(sa.Column("usd_to_ntd_rate", sa.Float(), nullable=False, server_default="32"))
        batch.add_column(sa.Column("project_rule", sa.Text(), nullable=False, server_default=""))
        batch.add_column(sa.Column("project_rule_synced_sha", sa.String(length=64), nullable=False, server_default=""))
        batch.add_column(sa.Column("agent_overrides", sa.JSON(), nullable=False, server_default="{}"))

    op.create_table(
        "intent_footprints",
        sa.Column("intent_id", sa.Uuid(), nullable=False),
        sa.Column("intent_version", sa.Integer(), nullable=False),
        sa.Column("repo_ref", sa.String(length=64), nullable=False),
        sa.Column("keywords", sa.JSON(), nullable=False),
        sa.Column("files", sa.JSON(), nullable=False),
        sa.Column("symbols", sa.JSON(), nullable=False),
        sa.Column("apis", sa.JSON(), nullable=False),
        sa.Column("tables", sa.JSON(), nullable=False),
        sa.Column("invariants", sa.JSON(), nullable=False),
        sa.Column("explorer", sa.String(length=80), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["intent_id"], ["intents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_intent_footprints_intent_id"), "intent_footprints", ["intent_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_intent_footprints_intent_id"), table_name="intent_footprints")
    op.drop_table("intent_footprints")
    with op.batch_alter_table("project_settings") as batch:
        for col in ("agent_overrides", "project_rule_synced_sha", "project_rule", "usd_to_ntd_rate", "ai_budget_per_intent_ntd", "conflict_sensitivity"):
            batch.drop_column(col)
    with op.batch_alter_table("conflicts") as batch:
        batch.drop_index("ix_conflicts_detected_stage")
        batch.drop_column("detected_by")
        batch.drop_column("detected_stage")
