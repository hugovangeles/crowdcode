"""opencode becomes the central coding agent; Claude Code, Codex and Gemini CLI adapters are removed

Revision ID: f3b8c1d2e4a5
Revises: e9a4b2c7d1f3
Create Date: 2026-12-09 23:10:00
"""
from typing import Sequence, Union

from alembic import op

revision: str = "f3b8c1d2e4a5"
down_revision: Union[str, None] = "e9a4b2c7d1f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Tutorial projects stay on the deterministic built-in agent.
    op.execute(
        "UPDATE project_settings SET preferred_coding_agent = 'opencode' "
        "WHERE preferred_coding_agent IN ('claude_code', 'openai_codex', 'gemini_cli', 'local_workspace_agent') "
        "AND project_id NOT IN (SELECT project_id FROM tutorial_sessions)"
    )


def downgrade() -> None:
    pass  # the old choices are gone; nothing to restore
