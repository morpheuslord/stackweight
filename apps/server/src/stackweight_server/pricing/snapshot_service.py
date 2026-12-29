"""Load price snapshots into PostgreSQL: refresh from a provider or import a snapshot file.

A load runs in this order:

1. A ``price_snapshots`` row is committed with status ``building``, so a load that dies is
   still visible.
2. Rows are written with ``COPY`` in batches, inside one transaction.
   The big clouds' lists are read piece by piece (see
   :mod:`stackweight.pricing.fetchers.careful`): a piece that cannot be read, and one whose
   edition the active snapshot already has, keeps its rows from the active snapshot.
3. The row count of every service is compared with the provider's active snapshot. A service
   that lost more than :data:`MAX_ROW_DROP` of its rows (or vanished) keeps the rows it had,
   unless ``force`` is set, because a half-downloaded price list would otherwise replace a
   good one. When that leaves nothing new to use, the load is rejected.
4. In the same transaction the new snapshot becomes ``active`` and the previous one
   ``superseded``. Its ``meta`` records the rows per service and per service and region,
   which the Admin > Prices page shows. Readers see either the old prices or the new
   ones, never a mix. ``meta`` also says for every service when its prices were last read,
   so prices that were kept are never taken for new ones.
   Prices read from published pages are few and each one is found on its own, so a page that
   changes can lose one price of many. Such a price keeps its last known row, with the date
   it was read, and the problem is recorded in ``meta``. So does a price that jumped by more
   than :data:`MAX_PAGE_JUMP` times, which is more often a rewritten page than a new price.
5. Snapshots beyond ``keep`` for the provider are deleted with their rows.
6. After the commit the table is analysed, so the planner knows about the new rows.

A rejected or failed load is rolled back and its snapshot row marked ``failed``; the active
snapshot stays as it was.
"""

from __future__ import annotations

import json
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from itertools import islice
from pathlib import Path
from typing import Any, Final

import psycopg
import structlog
from psycopg import sql
from psycopg.types.json import Jsonb

from stackweight.pricing.fetchers.azure import PLACELESS, PLACELESS_REGIONS
from stackweight.pricing.fetchers.base import PartFetcher, PriceFetcher, PriceRow
from stackweight.pricing.fetchers.careful import CarefulPull, PartOutcome, part_key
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
MAX_PAGE_JUMP: Final = 3
"""How many times higher or lower a price read from a page may be than the last one read."""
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


def _far_apart(before: Decimal, after: Decimal) -> bool:
    """Whether two readings of a price differ by more than :data:`MAX_PAGE_JUMP`.

    A price that was free or becomes free counts too.
    """
    low, high = sorted((before, after))
    return high > low * MAX_PAGE_JUMP


def _by_service(regions: Mapping[tuple[str, str], int]) -> Counter[str]:
    out: Counter[str] = Counter()
    for (service, _), count in regions.items():
        out[service] += count
    return out


class SnapshotService:
    """Loads and activates price snapshots.

    Args:
        dsn: A ``postgresql://`` connection string.
        keep: Snapshots kept per provider, the active one included.
        batch_size: Rows per ``COPY`` batch.
        connect: Opens a connection; tests can pass their own.
        sleep: Waits before a piece of a price list is tried again; tests pass their own.
    """

    def __init__(
        self,
        dsn: str,
        *,
        keep: int = 3,
        batch_size: int = BATCH_SIZE,
        connect: Connect | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Keep the settings."""
        self._sleep = sleep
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
        if isinstance(fetcher, PartFetcher):
            with self._connect() as conn:
                known = {} if force else self._known_editions(conn, provider)
            pull = CarefulPull(fetcher, services, regions, known=known, sleep=self._sleep)
            return self._load(provider, "fetch", pull, meta, force=force)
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
                if pages is not None and not force:
                    rows = self._plausible(conn, provider, rows, pages)
                counts = self._copy(conn, snapshot_id, provider, rows, regions)
                if pages is not None:
                    kept = self._last_known(conn, provider, pages.unread)
                    counts += self._copy(conn, snapshot_id, provider, kept, regions)
                    self._note_problems(conn, snapshot_id, pages.problems, len(kept))
                wanted = meta.get("regions")
                previous = self._active_counts(conn, provider, wanted)
                if isinstance(rows, CarefulPull):
                    counts = self._settle(
                        conn,
                        snapshot_id,
                        provider,
                        rows.outcomes,
                        previous,
                        regions,
                        wanted,
                        force=force,
                    )
                else:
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
    def _plausible(
        conn: psycopg.Connection[Any],
        provider: str,
        rows: Iterable[PriceRow],
        pages: PageFetcher,
    ) -> list[PriceRow]:
        """Hold back a price that a page gave and that is far from the last one read there.

        A page that was rewritten can put another figure where the price stood. Such a price
        counts as unread, so its last known row stays in use, until someone who has looked at
        the page forces a pull.
        """
        type Name = tuple[str, str, str, str]
        found: dict[Name, list[PriceRow]] = {}
        for row in rows:
            source, price = (row.attributes.get(k, "") for k in ("source", "price"))
            found.setdefault((row.service, row.region, source, price), []).append(row)
        last = {
            (tuple(map(str, name)), start): usd
            for *name, start, usd in conn.execute(
                "SELECT p.service, p.region, p.attributes ->> 'source', p.attributes ->> 'price', "
                "p.tier_start, p.usd_per_unit FROM prices p JOIN price_snapshots s "
                "ON s.id = p.snapshot_id WHERE s.status = 'active' AND p.provider = %s",
                [provider],
            ).fetchall()
        }
        out: list[PriceRow] = []
        for name, group in found.items():
            for row in group:
                before = last.get((name, row.tier_start))
                if before is not None and _far_apart(before, row.usd_per_unit):
                    service, region, source, price = name
                    pages.unread.append(UnreadPrice(service, source, price, region))
                    pages.problems.append(
                        f"{source} {price}: the page now gives ${row.usd_per_unit.normalize():f}, "
                        f"far from the last ${before.normalize():f}, which stays in use; look at "
                        "the page and force a pull if it is right"
                    )
                    break
            else:
                out.extend(group)
        return out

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
    def _active_counts(
        conn: psycopg.Connection[Any], provider: str, regions: list[str] | None = None
    ) -> dict[str, int]:
        """Return the active rows per service, of ``regions`` alone when they are given.

        Asking for fewer regions than before is no loss of prices.
        """
        rows = conn.execute(
            "SELECT p.service, count(*) FROM prices p JOIN price_snapshots s "
            "ON s.id = p.snapshot_id WHERE s.provider = %s AND s.status = 'active' "
            "AND (%s::text[] IS NULL OR p.region = ANY(%s)) GROUP BY p.service",
            [provider, regions, regions],
        ).fetchall()
        return {str(service): int(count) for service, count in rows}

    @staticmethod
    def _active_meta(conn: psycopg.Connection[Any], provider: str) -> tuple[dict[str, Any], str]:
        """Return the active snapshot's ``meta`` and when it was read, or nothing."""
        found = conn.execute(
            "SELECT meta, started_at FROM price_snapshots "
            "WHERE provider = %s AND status = 'active'",
            [provider],
        ).fetchone()
        return ({}, "") if found is None else (found[0] or {}, found[1].isoformat())

    def _known_editions(self, conn: psycopg.Connection[Any], provider: str) -> dict[str, str]:
        meta, _ = self._active_meta(conn, provider)
        return {str(k): str(v) for k, v in (meta.get("editions") or {}).items()}

    def _settle(
        self,
        conn: psycopg.Connection[Any],
        snapshot_id: uuid.UUID,
        provider: str,
        outcomes: list[PartOutcome],
        previous: Mapping[str, int],
        regions: Counter[tuple[str, str]],
        wanted: list[str] | None,
        *,
        force: bool,
    ) -> Counter[str]:
        """Let the last known prices stand in for what was not read, and say so in ``meta``.

        Raises:
            SnapshotRejected: No service has prices that are new or known to be current.
        """
        before, before_at = self._active_meta(conn, provider)
        old_states: dict[str, Any] = before.get("service_states") or {}
        now = datetime.now(UTC).isoformat()
        states: dict[str, dict[str, Any]] = {}
        problems: list[str] = []
        editions: dict[str, str] = {}
        kept = 0

        def read_at(service: str) -> str:
            return str((old_states.get(service) or {}).get("read_at") or before_at)

        def fall_back(service: str, region: str | None, why: str) -> None:
            nonlocal kept
            carried = self._carry(conn, snapshot_id, provider, service, region, regions)
            kept += carried
            place = f" in {region}" if region else ""
            if carried:
                states[service] = {"state": "kept", "read_at": read_at(service), "why": why}
                told = f"the prices of {read_at(service)[:10]} stay in use"
            else:
                states.setdefault(service, {"state": "missing", "read_at": None, "why": why})
                told = "there are no earlier prices to use"
            problems.append(f"{service}{place}: {why}; {told}")

        fresh: dict[str, str] = {}
        for part in sorted(outcomes, key=lambda o: (o.service, o.region or "")):
            if part.state == "unchanged":
                self._carry(conn, snapshot_id, provider, part.service, part.region, regions)
            if part.state in {"read", "unchanged"}:
                if part.version:
                    editions[part_key(part.service, part.region)] = part.version
                if fresh.get(part.service) != "read":
                    fresh[part.service] = part.state
            elif part.state == "failed":
                fall_back(part.service, part.region, part.error or "it could not be read")
        for service, state in fresh.items():
            if service in states:
                states[service]["state"] = "partly"
            else:
                states[service] = {"state": state, "read_at": now}
        for service in sorted({o.service for o in outcomes} - states.keys()):
            fall_back(service, None, "the provider's list gave no price under this name")
        for service in [] if force else sorted(previous.keys() & fresh.keys()):
            here = {k: n for k, n in regions.items() if wanted is None or k[1] in wanted}
            lost = row_count_problems({service: previous[service]}, _by_service(here))
            if not lost:
                continue
            conn.execute(
                "DELETE FROM prices WHERE snapshot_id = %s AND service = %s",
                [snapshot_id, service],
            )
            for key in [k for k in regions if k[0] == service]:
                del regions[key]
            for name in [k for k in editions if k.startswith(f"{service}|")]:
                del editions[name]
            del fresh[service], states[service]
            fall_back(service, None, lost[0])
        if not fresh:
            raise SnapshotRejected(snapshot_id, problems or ["no price could be read"])
        conn.execute(
            "UPDATE price_snapshots SET meta = meta || %s WHERE id = %s",
            [Jsonb({"service_states": states, "editions": editions}), snapshot_id],
        )
        self._note_problems(conn, snapshot_id, problems, kept)
        return _by_service(regions)

    @staticmethod
    def _carry(
        conn: psycopg.Connection[Any],
        snapshot_id: uuid.UUID,
        provider: str,
        service: str,
        region: str | None,
        regions: Counter[tuple[str, str]],
    ) -> int:
        """Copy a service's rows (of one region when given) from the active snapshot."""
        place = None if region == PLACELESS else region
        copied = [c for c in _COLUMNS if c not in ("id", "snapshot_id")]
        statement = sql.SQL(
            "WITH added AS (INSERT INTO prices (id, snapshot_id, {into}) "
            "SELECT gen_random_uuid(), %s, {of} "
            "FROM prices p JOIN price_snapshots s ON s.id = p.snapshot_id "
            "WHERE s.provider = %s AND s.status = 'active' AND p.service = %s "
            "AND (%s::text IS NULL OR p.region = %s) "
            "AND (NOT %s OR p.region = ANY(%s)) RETURNING region) "
            "SELECT region, count(*) FROM added GROUP BY region"
        ).format(
            into=sql.SQL(", ").join(sql.Identifier(c) for c in copied),
            of=sql.SQL(", ").join(sql.Identifier("p", c) for c in copied),
        )
        found = conn.execute(
            statement,
            [
                snapshot_id,
                provider,
                service,
                place,
                place,
                region == PLACELESS,
                ["global", *PLACELESS_REGIONS],
            ],
        ).fetchall()
        for name, count in found:
            regions[service, str(name)] += int(count)
        return sum(int(count) for _, count in found)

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
