"""Keep the figures lists show beside each evaluation's documents.

The scan list and the project list show a total, a coverage score and the first bottleneck of
each scan. They read them out of the stored estimate and load documents, and PostgreSQL has to
unpack a whole document for each field it takes from it: a project with 3,000 scans of a small
stack took ten seconds to list. These columns are copies of those few parts. The database
generates them from the documents, so they cannot differ from them, and rows stored before
this revision get them too.

Adding them rewrites the table once: about a second for each 1,000 evaluations stored.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-25 12:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FIGURES = {
    "totals": "estimate -> 'totals'",
    "range_usd": "estimate -> 'range_usd'",
    "coverage": "estimate -> 'coverage'",
    "top_bottleneck": "load #> '{result,bottlenecks,0}'",
}


def upgrade() -> None:
    """Apply this revision."""
    # One statement, so the table is rewritten once and not once per column.
    added = ", ".join(
        f"ADD COLUMN {name} JSONB GENERATED ALWAYS AS ({source}) STORED"
        for name, source in _FIGURES.items()
    )
    op.execute(f"ALTER TABLE evaluations {added}")


def downgrade() -> None:
    """Revert this revision."""
    for name in reversed(_FIGURES):
        op.drop_column("evaluations", name)
