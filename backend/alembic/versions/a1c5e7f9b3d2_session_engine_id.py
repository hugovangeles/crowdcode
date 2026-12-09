"""agent sessions: id of the conversation inside the opencode engine

Revision ID: a1c5e7f9b3d2
Revises: a1d5c9e3f7b4
Create Date: 2026-12-09 23:30:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a1c5e7f9b3d2"
down_revision: Union[str, None] = "a1d5c9e3f7b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("agent_sessions") as batch:
        batch.add_column(sa.Column("engine_session_id", sa.String(length=120), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("agent_sessions") as batch:
        batch.drop_column("engine_session_id")
