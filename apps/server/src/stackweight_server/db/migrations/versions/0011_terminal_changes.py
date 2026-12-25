"""A terminal may ask to change projects.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-25 21:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW = ("asks_changes", "allow_changes")


def upgrade() -> None:
    """Apply this revision."""
    for name in _NEW:
        op.add_column(
            "device_sign_ins",
            sa.Column(name, sa.Boolean(), server_default=sa.text("false"), nullable=False),
        )


def downgrade() -> None:
    """Revert this revision."""
    for name in reversed(_NEW):
        op.drop_column("device_sign_ins", name)
