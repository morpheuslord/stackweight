"""The shop stack on a cluster, for tests of fitting, cost and load."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from stackweight.graph.build import StackGraph, build_graph
from stackweight.kubernetes.choice import ClusterChoice
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.snapshot_file import read_row_lines, write_snapshot
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from support.platform_prices import catalog

FIXTURES = Path(__file__).parents[1] / "fixtures"
STACKS = FIXTURES / "stacks" / "kubernetes"
SHOP = STACKS / "shop"
PRICE_ROWS = FIXTURES / "pricing" / "snapshots"
CREATED_AT = datetime(2026, 12, 25, tzinfo=UTC)


def snapshot(directory: Path, provider: str = "aws") -> Path:
    """Write the rows the Kubernetes tests use for ``provider`` as a snapshot."""
    path = directory / f"{provider}-kubernetes.jsonl.gz"
    write_snapshot(
        read_row_lines(PRICE_ROWS / f"{provider}_kubernetes.rows.jsonl"),
        path,
        provider=provider,
        source="fixture: provider price list, 2026-12-25",
        created_at=CREATED_AT,
    )
    return path


def graph(path: Path, choice: ClusterChoice | None = None, **options: object) -> StackGraph:
    """Parse and build the graph of the stack at ``path``."""
    made = ParseOptions(clusters={"": choice} if choice else {}, **options)  # type: ignore[arg-type]
    return build_graph(parse_stack(path, made), catalog())


def prices(directory: Path, *providers: str) -> SnapshotPriceSource:
    """Return a price source over the test rows of ``providers``."""
    return SnapshotPriceSource.load([snapshot(directory, p) for p in providers or ("aws",)])
