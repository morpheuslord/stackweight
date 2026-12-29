"""One reading of the running cloud for each environment.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-29 09:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ACTIVE = sa.text("status IN ('waiting', 'running')")

# The general reading of a project, or its newest one when it has no general one.
_ONE_READING = """
DELETE FROM cloud_readings USING (
    SELECT id, row_number() OVER (
        PARTITION BY project_id ORDER BY (environment = '') DESC, read_at DESC, id DESC
    ) AS place FROM cloud_readings
) AS ranked
WHERE ranked.id = cloud_readings.id AND ranked.place > 1
"""
_ONE_SCAN = """
UPDATE cloud_scans SET status = 'cancelled', finished_at = now(), step = NULL
WHERE status IN ('waiting', 'running') AND environment <> ''
"""


def upgrade() -> None:
    """Apply this revision."""
    for table in ("cloud_scans", "cloud_readings"):
        op.add_column(
            table,
            sa.Column("environment", sa.String(length=100), server_default="", nullable=False),
        )
    op.add_column("agent_keys", sa.Column("scanner_environment", sa.String(length=100)))
    op.drop_index("uq_cloud_scans_active", table_name="cloud_scans")
    op.create_index(
        "uq_cloud_scans_active",
        "cloud_scans",
        ["project_id", "environment"],
        unique=True,
        postgresql_where=_ACTIVE,
    )
    op.drop_constraint(op.f("uq_cloud_readings_project_id"), "cloud_readings", type_="unique")
    op.create_unique_constraint(
        op.f("uq_cloud_readings_project_id_environment"),
        "cloud_readings",
        ["project_id", "environment"],
    )


def downgrade() -> None:
    """Revert this revision. A project keeps one reading, and scans of an environment end."""
    op.execute(_ONE_READING)
    op.execute(_ONE_SCAN)
    op.drop_constraint(
        op.f("uq_cloud_readings_project_id_environment"), "cloud_readings", type_="unique"
    )
    op.create_unique_constraint(
        op.f("uq_cloud_readings_project_id"), "cloud_readings", ["project_id"]
    )
    op.drop_index("uq_cloud_scans_active", table_name="cloud_scans")
    op.create_index(
        "uq_cloud_scans_active",
        "cloud_scans",
        ["project_id"],
        unique=True,
        postgresql_where=_ACTIVE,
    )
    op.drop_column("agent_keys", "scanner_environment")
    for table in ("cloud_readings", "cloud_scans"):
        op.drop_column(table, "environment")
