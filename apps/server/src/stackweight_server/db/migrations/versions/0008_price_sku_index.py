"""Index price rows by SKU, so one price row is found without reading a whole snapshot.

The Admin > Prices page and a line item's "Price used" detail look up a row by its SKU. The
other price indexes start with the service and region, which a line item does not record,
so without this index a lookup read every row of the snapshot (8.7 million for AWS with
every region loaded). A hash index answers an equality lookup and is about half the size of
a B-tree on these SKUs, which are up to 60 characters long.

The index is built ``CONCURRENTLY``, so evaluations keep running during the upgrade.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-23 18:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this revision."""
    with op.get_context().autocommit_block():
        # A concurrent build that was interrupted leaves an invalid index behind.
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_prices_sku")
        op.execute("CREATE INDEX CONCURRENTLY ix_prices_sku ON prices USING hash (sku)")


def downgrade() -> None:
    """Revert this revision."""
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_prices_sku")
