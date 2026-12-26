"""Alerts of a project: rules, channels, what was raised and what was sent.

Four new tables; nothing that exists changes.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-25 21:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = ("cost_rise", "budget", "users", "first_limit", "old_prices", "scan_failed")


def _one_of(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=32)


def _keyed() -> list[sa.Column[object]]:
    now = sa.text("now()")
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
    ]


def _ref(name: str, target: str, gone: str, *, nullable: bool = True) -> sa.Column[object]:
    return sa.Column(name, sa.Uuid(), sa.ForeignKey(target, ondelete=gone), nullable=nullable)


_NOTHING = sa.text("'{}'::jsonb")
_NO_ITEMS = sa.text("'[]'::jsonb")


def _json(name: str, default: sa.TextClause) -> sa.Column[object]:
    return sa.Column(name, postgresql.JSONB(), server_default=default, nullable=False)


def _flag(name: str, default: str) -> sa.Column[object]:
    return sa.Column(name, sa.Boolean(), server_default=sa.text(default), nullable=False)


def upgrade() -> None:
    """Apply this revision."""
    time = sa.DateTime(timezone=True)
    op.create_table(
        "alert_rules",
        *_keyed(),
        _ref("project_id", "projects.id", "CASCADE", nullable=False),
        sa.Column("kind", _one_of("alert_kind", *_KINDS), nullable=False),
        sa.Column("amount", sa.Numeric()),
        _flag("percent", "false"),
        _flag("enabled", "true"),
        _json("seen", _NOTHING),
        _ref("created_by", "users.id", "SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_alert_rules_project_id", "alert_rules", ["project_id"])
    op.create_table(
        "alert_channels",
        *_keyed(),
        _ref("project_id", "projects.id", "CASCADE", nullable=False),
        sa.Column(
            "kind", _one_of("alert_channel_kind", "email", "slack", "webhook"), nullable=False
        ),
        sa.Column("name", sa.String(100), nullable=False),
        _json("emails", _NO_ITEMS),
        sa.Column("host", sa.String(255)),
        sa.Column("url_enc", sa.LargeBinary()),
        sa.Column("signing_key_enc", sa.LargeBinary()),
        _flag("enabled", "true"),
        _ref("created_by", "users.id", "SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_alert_channels_project_id", "alert_channels", ["project_id"])
    op.create_table(
        "alerts",
        *_keyed(),
        _ref("project_id", "projects.id", "CASCADE", nullable=False),
        _ref("rule_id", "alert_rules.id", "SET NULL"),
        sa.Column("kind", _one_of("alert_kind", *_KINDS), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("detail", sa.Text(), server_default="", nullable=False),
        sa.Column("ending", sa.String(300)),
        _json("facts", _NOTHING),
        _ref("scan_id", "scans.id", "SET NULL"),
        sa.Column("opened_at", time, server_default=sa.text("now()"), nullable=False),
        sa.Column("closed_at", time),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_alerts_project_id_opened_at", "alerts", ["project_id", "opened_at"])
    op.create_index("ix_alerts_scan_id", "alerts", ["scan_id"])
    op.create_index(
        "uq_alerts_open_rule",
        "alerts",
        ["rule_id"],
        unique=True,
        postgresql_where=sa.text("closed_at IS NULL"),
    )
    op.create_table(
        "alert_deliveries",
        *_keyed(),
        _ref("project_id", "projects.id", "CASCADE", nullable=False),
        _ref("alert_id", "alerts.id", "CASCADE"),
        _ref("channel_id", "alert_channels.id", "SET NULL"),
        sa.Column("channel_name", sa.String(100), nullable=False),
        sa.Column("receiver", sa.String(320), nullable=False),
        sa.Column("moment", _one_of("alert_moment", "opened", "closed", "test"), nullable=False),
        sa.Column(
            "status",
            _one_of("alert_delivery_status", "pending", "sent", "failed", "dropped"),
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_try_at", time, server_default=sa.text("now()"), nullable=False),
        sa.Column("sent_at", time),
        sa.Column("error", sa.String(300)),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_alert_deliveries_alert_id", "alert_deliveries", ["alert_id"])
    op.create_index("ix_alert_deliveries_channel_id", "alert_deliveries", ["channel_id"])
    op.create_index(
        "ix_alert_deliveries_project_id_created_at", "alert_deliveries", ["project_id", "created_at"]
    )
    op.create_index(
        "ix_alert_deliveries_due",
        "alert_deliveries",
        ["next_try_at"],
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    """Revert this revision."""
    for table in ("alert_deliveries", "alerts", "alert_channels", "alert_rules"):
        op.drop_table(table)
