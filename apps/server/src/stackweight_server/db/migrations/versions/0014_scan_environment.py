"""The environment a scan's code was read for.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-26 09:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this revision."""
    op.add_column("scans", sa.Column("environment", sa.String(length=100), nullable=True))


def downgrade() -> None:
    """Revert this revision."""
    op.drop_column("scans", "environment")
