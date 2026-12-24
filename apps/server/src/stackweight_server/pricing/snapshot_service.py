"""Load price snapshots into PostgreSQL: refresh from a provider or import a snapshot file.

A load runs in this order:

1. A ``price_snapshots`` row is committed with status ``building``, so a load that dies is
   still visible.
2. Rows are written with ``COPY`` in batches, inside one transaction.
3. The row count of every service is compared with the provider's active snapshot. A service
   that lost more than :data:`MAX_ROW_DROP` of its rows (or vanished) rejects the load,
   unless ``force`` is set, because a half-downloaded price list would otherwise replace a
   good one.
4. In the same transaction the new snapshot becomes ``active`` and the previous one
   ``superseded``. Its ``meta`` records the rows per service and per service and region,
   which the Admin > Prices page shows. Readers see either the old prices or the new
   ones, never a mix.
   Prices read from published pages are few and each one is found on its own, so a page that
   changes can lose one price of many. Such a price keeps its last known row, with the date
   it was read, and the problem is recorded in ``meta``.
5. Snapshots beyond ``keep`` for the provider are deleted with their rows.
6. After the commit the table is analysed, so the planner knows about the new rows.

A rejected or failed load is rolled back and its snapshot row marked ``failed``; the active
snapshot stays as it was.
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import islice
from pathlib import Path
from typing import Any, Final

import psycopg
import structlog
from psycopg.types.json import Jsonb

from stackweight.pricing.fetchers.base import PriceFetcher, PriceRow
from stackweight.pricing.fetchers.pages import PageFetcher, UnreadPrice
from stackweight.pricing.snapshot_file import read_snapshot
from stackweight_server.db.base import new_id
from stackweight_server.pricing.catalog_services import catalog_services

__all__ = [
    "MAX_ROW_DROP",
    "SnapshotRejected",
    "SnapshotResult",
    "SnapshotService",
    "catalog_services",
    "row_count_problems",
]

_log = structlog.get_logger(__name__)

BATCH_SIZE: Final = 10_000
MAX_PROBLEMS: Final = 50
"""Most unread prices described in a snapshot's ``meta``."""
MAX_ROW_DROP: Final = Decimal("0.2")
"""Largest fraction of a service's rows a refresh may lose without ``force``."""
_COLUMNS: Final = (
    "id",
    "snapshot_id",
    "provider",
    "service",
    "sku",
    "region",
    "unit",
    "usd_per_unit",
    "tier_start",
    "tier_end",
    "term",
    "attributes",
    "effective_from",
)

type Connect = Callable[[], psycopg.Connection[Any]]


class SnapshotRejected(Exception):
    """A load was refused by validation; the active snapshot is unchanged.

    Attributes:
        snapshot_id: The failed snapshot row.
        reasons: One plain sentence per service that failed the check.
    """

    def __init__(self, snapshot_id: uuid.UUID, reasons: list[str]) -> None:
        """Keep the snapshot and reasons."""
        self.snapshot_id = snapshot_id
        self.reasons = reasons
        super().__init__("; ".join(reasons))


@dataclass(frozen=True, slots=True)
class SnapshotResult:
    """An activated snapshot.

    Attributes:
        snapshot_id: Its id.
        provider: The provider.
        row_count: Rows stored.
        services: Rows per service.
        pruned: Older snapshots deleted.
    """

    snapshot_id: uuid.UUID
    provider: str
    row_count: int
    services: dict[str, int] = field(default_factory=dict)
    pruned: int = 0


def row_count_problems(previous: dict[str, int], new: dict[str, int]) -> list[str]:
    """Return a sentence for each service whose row count fell by more than allowed."""
    problems = []
    for service, before in sorted(previous.items()):
        after = new.get(service, 0)
        if before > 0 and Decimal(after) < Decimal(before) * (1 - MAX_ROW_DROP):
            problems.append(
                f"{service} has {after} rows, down from {before}; "
                f"more than {int(MAX_ROW_DROP * 100)} percent fewer"
            )
    return problems


class SnapshotService:
    """Loads and activates price snapshots.

    Args:
        dsn: A ``postgresql://`` connection string.
        keep: Snapshots kept per provider, the active one included.
        batch_size: Rows per ``COPY`` batch.
        connect: Opens a connection; tests can pass their own.
    """

    def __init__(
        self,
        dsn: str,
        *,
        keep: int = 3,
        batch_size: int = BATCH_SIZE,
        connect: Connect | None = None,
    ) -> None:
        """Keep the settings."""
        self._connect: Connect = connect or (lambda: psycopg.connect(dsn))
        self._keep = max(1, keep)
        self._batch = batch_size

    def refresh(
        self,
        provider: str,
        fetcher: PriceFetcher,
        *,
        services: set[str],
        regions: set[str] | None = None,
        force: bool = False,
    ) -> SnapshotResult:
        """Download a provider's prices with ``fetcher`` and activate them.

        Raises:
            SnapshotRejected: The row counts failed validation and ``force`` was not set.
            Exception: Whatever the fetcher raised; the snapshot is marked failed.
        """
        meta = {"services": sorted(services), "regions": sorted(regions) if regions else None}
        rows = fetcher.fetch(services, regions)
        pages = fetcher if isinstance(fetcher, PageFetcher) else None
        return self._load(provider, "fetch", rows, meta, force=force, pages=pages)

    def import_file(self, path: Path, *, force: bool = False) -> SnapshotResult:
        """Import a snapshot file written by ``stackweight pricing snapshot``.

        Raises:
            SnapshotCorrupt: The file is damaged or does not match its header.
            SnapshotRejected: The row counts failed validation and ``force`` was not set.
        """
        header, rows = read_snapshot(path)
        meta = {
            "file_source": header.source[:200],
            "file_created_at": header.created_at.isoformat(),
            "file_sha256": header.sha256_of_rows,
        }
        return self._load(header.provider, "import", rows, meta, force=force)

    def _load(
        self,
        provider: str,
        source: str,
        rows: Iterable[PriceRow],
        meta: dict[str, Any],
        *,
        force: bool,
        pages: PageFetcher | None = None,
    ) -> SnapshotResult:
        snapshot_id = new_id()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO price_snapshots (id, provider, status, source, started_at, "
                "row_count, meta) VALUES (%s, %s, 'building', %s, now(), 0, %s)",
                [snapshot_id, provider, source, Jsonb(meta)],
            )
            conn.commit()
            try:
                regions: Counter[tuple[str, str]] = Counter()
                counts = self._copy(conn, snapshot_id, provider, rows, regions)
                if pages is not None:
                    kept = self._last_known(conn, provider, pages.unread)
                    counts += self._copy(conn, snapshot_id, provider, kept, regions)
                    self._note_problems(conn, snapshot_id, pages.problems, len(kept))
                previous = self._active_counts(conn, provider)
                problems = [] if force else row_count_problems(previous, counts)
                if problems:
                    raise SnapshotRejected(snapshot_id, problems)
                total = sum(counts.values())
                self._activate(conn, snapshot_id, provider, total, counts, regions, force=force)
                pruned = self._prune(conn, provider)
                conn.commit()
            except BaseException as exc:
                conn.rollback()
                self._mark_failed(conn, snapshot_id, exc)
                raise
            self._analyze(conn)
        _log.info(
            "price_snapshot_activated",
            provider=provider,
            snapshot_id=str(snapshot_id),
            rows=total,
            pruned=pruned,
        )
        return SnapshotResult(snapshot_id, provider, total, dict(counts), pruned)

    def _copy(
        self,
        conn: psycopg.Connection[Any],
        snapshot_id: uuid.UUID,
        provider: str,
        rows: Iterable[PriceRow],
        regions: Counter[tuple[str, str]] | None = None,
    ) -> Counter[str]:
        counts: Counter[str] = Counter()
        by_region: Counter[tuple[str, str]] = Counter() if regions is None else regions
        statement = f"COPY prices ({', '.join(_COLUMNS)}) FROM STDIN"
        iterator: Iterator[PriceRow] = iter(rows)
        while batch := list(islice(iterator, self._batch)):
            with conn.cursor() as cur, cur.copy(statement) as copy:
                for row in batch:
                    if row.provider != provider:
                        msg = f"a {row.provider} row was found in a {provider} snapshot"
                        raise ValueError(msg)
                    copy.write_row(
                        (
                            new_id(),
                            snapshot_id,
                            row.provider,
                            row.service,
                            row.sku,
                            row.region,
                            row.unit,
                            row.usd_per_unit,
                            row.tier_start,
                            row.tier_end,
                            row.term,
                            json.dumps(row.attributes, sort_keys=True),
                            row.effective_from,
                        )
                    )
                    counts[row.service] += 1
                    by_region[row.service, row.region] += 1
        return counts

    @staticmethod
    def _last_known(
        conn: psycopg.Connection[Any], provider: str, unread: Iterable[UnreadPrice]
    ) -> list[PriceRow]:
        """Return the active snapshot's rows of prices that could not be read this time."""
        rows: list[PriceRow] = []
        for price in unread:
            found = conn.execute(
                "SELECT p.sku, p.unit, p.usd_per_unit, p.tier_start, p.tier_end, p.term, "
                "p.attributes, p.effective_from FROM prices p JOIN price_snapshots s "
                "ON s.id = p.snapshot_id WHERE s.status = 'active' AND p.provider = %s "
                "AND p.service = %s AND p.region = %s AND p.attributes ->> 'source' = %s "
                "AND p.attributes ->> 'price' = %s ORDER BY p.sku",
                [provider, price.service, price.region, price.source, price.sku],
            ).fetchall()
            for sku, unit, usd, start, end, term, attributes, read_on in found:
                rows.append(
                    PriceRow(
                        provider=provider,
                        service=price.service,
                        sku=sku,
                        region=price.region,
                        unit=unit,
                        usd_per_unit=usd,
                        tier_start=start,
                        tier_end=end,
                        term=term,
                        attributes=attributes,
                        effective_from=read_on,
                    )
                )
        return rows

    @staticmethod
    def _note_problems(
        conn: psycopg.Connection[Any], snapshot_id: uuid.UUID, problems: list[str], kept: int
    ) -> None:
        conn.execute(
            "UPDATE price_snapshots SET meta = meta || %s WHERE id = %s",
            [
                Jsonb({"problems": [p[:300] for p in problems[:MAX_PROBLEMS]], "kept": kept}),
                snapshot_id,
            ],
        )

    @staticmethod
    def _analyze(conn: psycopg.Connection[Any]) -> None:
        """Refresh the planner's statistics for ``prices`` after a load.

        A load adds and removes millions of rows at once. Until autovacuum gets to the table
        the planner believes the new snapshot has no rows and reads every row of a service
        and region for each price query, so the statistics are refreshed straight away. The
        new prices are already active; a failure here only leaves that to autovacuum.
        """
        try:
            conn.execute("ANALYZE prices")
            conn.commit()
        except psycopg.Error:
            conn.rollback()
            _log.warning("price_snapshot_analyze_failed")

    @staticmethod
    def _active_counts(conn: psycopg.Connection[Any], provider: str) -> dict[str, int]:
        rows = conn.execute(
            "SELECT p.service, count(*) FROM prices p JOIN price_snapshots s "
            "ON s.id = p.snapshot_id WHERE s.provider = %s AND s.status = 'active' "
            "GROUP BY p.service",
            [provider],
        ).fetchall()
        return {str(service): int(count) for service, count in rows}

    @staticmethod
    def _activate(
        conn: psycopg.Connection[Any],
        snapshot_id: uuid.UUID,
        provider: str,
        total: int,
        counts: Counter[str],
        regions: Counter[tuple[str, str]],
        *,
        force: bool,
    ) -> None:
        coverage: dict[str, dict[str, int]] = {}
        for (service, region), n in sorted(regions.items()):
            coverage.setdefault(service, {})[region] = n
        conn.execute(
            "UPDATE price_snapshots SET status = 'superseded', updated_at = now() "
            "WHERE provider = %s AND status = 'active'",
            [provider],
        )
        conn.execute(
            "UPDATE price_snapshots SET status = 'active', activated_at = now(), "
            "updated_at = now(), row_count = %s, meta = meta || %s WHERE id = %s",
            [
                total,
                Jsonb(
                    {
                        "service_rows": dict(sorted(counts.items())),
                        "region_rows": coverage,
                        "forced": force,
                    }
                ),
                snapshot_id,
            ],
        )

    def _prune(self, conn: psycopg.Connection[Any], provider: str) -> int:
        result = conn.execute(
            "DELETE FROM price_snapshots WHERE id IN ("
            "  SELECT id FROM price_snapshots WHERE provider = %s AND status <> 'active' "
            "  AND status <> 'building' ORDER BY started_at DESC, id DESC OFFSET %s)",
            [provider, self._keep - 1],
        )
        return result.rowcount

    @staticmethod
    def _mark_failed(
        conn: psycopg.Connection[Any], snapshot_id: uuid.UUID, exc: BaseException
    ) -> None:
        reasons = exc.reasons if isinstance(exc, SnapshotRejected) else []
        try:
            conn.execute(
                "UPDATE price_snapshots SET status = 'failed', updated_at = now(), "
                "meta = meta || %s WHERE id = %s",
                [Jsonb({"error_type": type(exc).__name__, "reasons": reasons}), snapshot_id],
            )
            conn.commit()
        except psycopg.Error:  # pragma: no cover - the connection itself is gone
            _log.warning("price_snapshot_mark_failed_error", snapshot_id=str(snapshot_id))
