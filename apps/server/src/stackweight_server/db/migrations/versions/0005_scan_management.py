"""Scan numbers, display names and edited revisions.

Each scan gets a number within its project (``Scan #3``). Numbers are never reused: the
project counts the scans it has made, deleted ones included. Existing scans are numbered by
age. A scan made by editing another scan's files records that
scan as its parent; deleting the parent keeps the revision.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-23 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this revision."""
    op.add_column("scans", sa.Column("number", sa.Integer(), nullable=True))
    op.add_column("scans", sa.Column("name", sa.String(length=200), nullable=True))
    op.add_column("scans", sa.Column("parent_scan_id", sa.Uuid(), nullable=True))
    op.execute(
        """
        UPDATE scans SET number = numbered.n
        FROM (
            SELECT id, row_number() OVER (PARTITION BY project_id ORDER BY created_at, id) AS n
            FROM scans
        ) AS numbered
        WHERE scans.id = numbered.id
        """
    )
    op.alter_column("scans", "number", nullable=False)
    op.add_column(
        "projects",
        sa.Column("scan_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.execute(
        """
        UPDATE projects SET scan_count = counted.n
        FROM (SELECT project_id, max(number) AS n FROM scans GROUP BY project_id) AS counted
        WHERE projects.id = counted.project_id
        """
    )
    op.create_unique_constraint(op.f("uq_scans_project_id_number"), "scans", ["project_id", "number"])
    op.create_foreign_key(
        op.f("fk_scans_parent_scan_id_scans"),
        "scans",
        "scans",
        ["parent_scan_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(op.f("ix_scans_parent_scan_id"), "scans", ["parent_scan_id"], unique=False)


def downgrade() -> None:
    """Revert this revision."""
    op.drop_index(op.f("ix_scans_parent_scan_id"), table_name="scans")
    op.drop_constraint(op.f("fk_scans_parent_scan_id_scans"), "scans", type_="foreignkey")
    op.drop_constraint(op.f("uq_scans_project_id_number"), "scans", type_="unique")
    op.drop_column("projects", "scan_count")
    op.drop_column("scans", "parent_scan_id")
    op.drop_column("scans", "name")
    op.drop_column("scans", "number")
