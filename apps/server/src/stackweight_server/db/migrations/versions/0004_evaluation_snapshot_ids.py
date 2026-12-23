"""The price snapshot each evaluation read, per provider.

Evaluations stored before this revision have none recorded; the reprice job evaluates their
baselines again once, which records them.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-23 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this revision."""
    op.add_column(
        "evaluations",
        sa.Column("snapshot_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    """Revert this revision."""
    op.drop_column("evaluations", "snapshot_ids")
