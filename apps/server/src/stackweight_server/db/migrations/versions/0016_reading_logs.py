"""Until when what logs said is kept with a reading of the running cloud.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-29 07:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this revision."""
    op.add_column("cloud_readings", sa.Column("logs_until", sa.DateTime(timezone=True)))


def downgrade() -> None:
    """Revert this revision."""
    op.drop_column("cloud_readings", "logs_until")
