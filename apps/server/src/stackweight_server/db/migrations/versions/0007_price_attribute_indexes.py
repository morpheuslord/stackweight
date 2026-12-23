"""Index the price attributes the price queries filter on; drop the GIN index.

With every AWS region loaded the ``prices`` table holds about 8.7 million rows, EC2 about
270,000 of them per region. The GIN index on ``attributes`` matched values such as
``Linux`` or ``Shared`` in millions of rows, so the planner either skipped it and read every
EC2 row of the region or used it and read most of the index; a price query took 0.2 to
0.35 seconds. Two expression indexes on the attributes nearly every query names take that
to a few milliseconds. The GIN index also made a price import about three times slower and
took about 1.9 GB.

The indexes are built ``CONCURRENTLY``, so evaluations keep running during the upgrade.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-23 15:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEXES = {
    "ix_prices_instance_type": "instanceType",
    "ix_prices_product_family": "productFamily",
}


def upgrade() -> None:
    """Apply this revision."""
    with op.get_context().autocommit_block():
        for name, key in _INDEXES.items():
            # A concurrent build that was interrupted leaves an invalid index behind.
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(
                f"CREATE INDEX CONCURRENTLY {name} ON prices "
                f"(snapshot_id, service, region, (attributes ->> '{key}'))"
            )
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_prices_attributes")
        op.execute("ANALYZE prices")


def downgrade() -> None:
    """Revert this revision."""
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_prices_attributes ON prices "
            "USING gin (attributes)"
        )
        for name in _INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
