"""Readings of the running cloud, and the scans that make them.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-29 05:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import SchemaItem

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUSES = ("waiting", "running", "done", "failed", "cancelled")


def _keyed(name: str) -> list[SchemaItem]:
    now = sa.text("now()")
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{name}")),
    ]


def _to(name: str, column: str, table: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{table}.id"], name=op.f(f"fk_{name}_{column}_{table}"), ondelete=ondelete
    )


def upgrade() -> None:
    """Apply this revision."""
    op.create_table(
        "cloud_scans",
        *_keyed("cloud_scans"),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                *_STATUSES,
                name="cloud_scan_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("scheduled", sa.Boolean(), nullable=False),
        sa.Column("scope", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("accounts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("taken_by", sa.Uuid(), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("step", sa.String(length=300), nullable=True),
        sa.Column("done", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        _to("cloud_scans", "project_id", "projects", "CASCADE"),
        _to("cloud_scans", "requested_by", "users", "SET NULL"),
        _to("cloud_scans", "taken_by", "agent_keys", "SET NULL"),
    )
    op.create_index(
        "uq_cloud_scans_active",
        "cloud_scans",
        ["project_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('waiting', 'running')"),
    )
    op.create_index(
        "ix_cloud_scans_project_created", "cloud_scans", ["project_id", "created_at"], unique=False
    )
    op.create_table(
        "cloud_readings",
        *_keyed("cloud_readings"),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("scan_id", sa.Uuid(), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("document", sa.LargeBinary(), nullable=False),
        _to("cloud_readings", "project_id", "projects", "CASCADE"),
        _to("cloud_readings", "scan_id", "cloud_scans", "SET NULL"),
        sa.UniqueConstraint("project_id", name=op.f("uq_cloud_readings_project_id")),
    )


def downgrade() -> None:
    """Revert this revision."""
    op.drop_table("cloud_readings")
    op.drop_index("ix_cloud_scans_project_created", table_name="cloud_scans")
    op.drop_index("uq_cloud_scans_active", table_name="cloud_scans")
    op.drop_table("cloud_scans")
