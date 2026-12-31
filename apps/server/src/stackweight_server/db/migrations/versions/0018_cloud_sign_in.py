"""Sign-ins to clouds from the web app, and scanner keys that work for every project.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-31 05:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ONE_OWNER = "num_nonnulls(project_id, user_id) = 1"
_OR_A_SCANNER = (
    f"{_ONE_OWNER} OR (num_nonnulls(project_id, user_id) = 0 "
    "AND scopes = '[\"security.scan\"]'::jsonb)"
)


def _keyed() -> list[sa.Column[object]]:
    now = sa.text("now()")
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
    ]


def upgrade() -> None:
    """Apply this revision."""
    op.create_table(
        "cloud_identity_keys",
        sa.Column("private_enc", sa.LargeBinary(), nullable=False),
        sa.Column("public", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        *_keyed(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cloud_identity_keys")),
    )
    op.create_table(
        "cloud_sign_ins",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=100), server_default="", nullable=False),
        sa.Column("cloud", sa.String(length=10), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("secret_enc", sa.LargeBinary(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        *_keyed(),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_cloud_sign_ins_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_cloud_sign_ins_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cloud_sign_ins")),
        sa.UniqueConstraint(
            "project_id",
            "environment",
            "cloud",
            name=op.f("uq_cloud_sign_ins_project_id_environment_cloud"),
        ),
    )
    op.drop_constraint(op.f("ck_agent_keys_owner"), "agent_keys", type_="check")
    op.create_check_constraint(op.f("ck_agent_keys_owner"), "agent_keys", _OR_A_SCANNER)


def downgrade() -> None:
    """Revert this revision. Keys for every project are gone, and so are the sign-ins."""
    op.execute("DELETE FROM agent_keys WHERE project_id IS NULL AND user_id IS NULL")
    op.drop_constraint(op.f("ck_agent_keys_owner"), "agent_keys", type_="check")
    op.create_check_constraint(op.f("ck_agent_keys_owner"), "agent_keys", _ONE_OWNER)
    op.drop_table("cloud_sign_ins")
    op.drop_table("cloud_identity_keys")
