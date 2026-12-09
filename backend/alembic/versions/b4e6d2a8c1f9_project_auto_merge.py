"""project settings: ship agent-session changes automatically (default on)

Revision ID: b4e6d2a8c1f9
Revises: a1c5e7f9b3d2
Create Date: 2026-12-09 23:55:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b4e6d2a8c1f9"
down_revision: Union[str, None] = "a1c5e7f9b3d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("project_settings") as batch:
        batch.add_column(sa.Column("auto_merge", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    with op.batch_alter_table("project_settings") as batch:
        batch.drop_column("auto_merge")
