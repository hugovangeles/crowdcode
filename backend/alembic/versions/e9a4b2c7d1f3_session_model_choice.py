"""agent sessions: the model the person picked for a session

Revision ID: e9a4b2c7d1f3
Revises: d8e3f5a1c6b2
Create Date: 2026-12-09 22:50:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e9a4b2c7d1f3"
down_revision: Union[str, None] = "d8e3f5a1c6b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("agent_sessions") as batch:
        batch.add_column(sa.Column("model_ref", sa.String(length=200), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("agent_sessions") as batch:
        batch.drop_column("model_ref")
