"""Who created each project, and agent key scopes.

Projects made before this revision have no recorded creator. Existing agent keys keep what
they could do: send scans only.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-22 20:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this revision."""
    op.add_column("projects", sa.Column("created_by", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_projects_created_by_users"),
        "projects",
        "users",
        ["created_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "agent_keys",
        sa.Column(
            "scopes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[\"scan.submit\"]'::jsonb"),
        ),
    )
    # The default only fills existing rows; new keys always name their scopes.
    op.alter_column("agent_keys", "scopes", server_default=None)


def downgrade() -> None:
    """Revert this revision."""
    op.drop_column("agent_keys", "scopes")
    op.drop_constraint(op.f("fk_projects_created_by_users"), "projects", type_="foreignkey")
    op.drop_column("projects", "created_by")
