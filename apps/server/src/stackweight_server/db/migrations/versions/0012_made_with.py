"""What each scan was made with and each evaluation used: load version, prices and settings.

A scan's first evaluation uses what was in force when the scan arrived, however late a worker
gets to it, and a comparison looks at an evaluation with the settings of its time. Rows from
before stay empty: they are read with the present settings, as they were until now.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-25 21:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this revision."""
    op.add_column("scans", sa.Column("made_with", postgresql.JSONB(), nullable=True))
    op.add_column("evaluations", sa.Column("made_with", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    """Revert this revision."""
    op.drop_column("evaluations", "made_with")
    op.drop_column("scans", "made_with")
