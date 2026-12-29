"""A price source backed by the ``prices`` table, for the estimate engine.

Synchronous (psycopg 3), because the estimate engine is synchronous and runs in worker
threads. Only rows of each provider's ``active`` snapshot are read. Attribute filters match
exactly as :func:`stackweight.pricing.matcher.filters_match` describes: exact keys are
pushed down as text comparisons (``attributes ->> 'instanceType' = ...``), wildcard and
operator keys as ``LIKE`` tests, and every returned row is checked again with
``filters_match``.

With every AWS region loaded one service and region can hold a quarter of a million rows
(EC2), so each query must reach far fewer rows than that. Two expression indexes serve the
attributes nearly every price filter names, :data:`INDEXED_ATTRIBUTES`; the key is written
into the SQL as a literal so the planner can match it with the index expression.
"""

from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping
from decimal import Decimal
from typing import Any, Final

import psycopg
from psycopg import sql

from stackweight.pricing.matcher import filters_match
from stackweight.pricing.published_specs import PUBLISHED_PROVIDERS, published_spec
from stackweight.pricing.source import InstanceSpec, PricePoint, PriceQuery

__all__ = [
    "DEFAULT_CACHE_POINTS",
    "INDEXED_ATTRIBUTES",
    "NO_SNAPSHOT",
    "PgPriceSource",
    "filter_condition",
    "find_statement",
]

NO_SNAPSHOT: Final = "none"
"""Snapshot id reported for a provider with no active snapshot."""

_OPERATORS: Final = ("_not_contains", "_isuffix", "_suffix", "_prefix", "_contains", "_name")
_NUMBER = re.compile(r"(\d+(?:\.\d+)?)")
_AWS_SPEC_SERVICES: Final = {"db.": "AmazonRDS", "cache.": "AmazonElastiCache"}
"""The service whose price rows give a size, by the size's prefix; EC2 for the others."""
_STREAM_CHUNK: Final = 1000
DEFAULT_CACHE_POINTS: Final = 20_000
"""Most price points :class:`PgPriceSource` keeps cached (each holds its row's attributes)."""
INDEXED_ATTRIBUTES: Final = ("instanceType", "productFamily")
"""Attributes with an index on ``(snapshot_id, service, region, attributes ->> key)``."""

type Connect = Callable[[], psycopg.Connection[Any]]


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _wildcard(column: sql.Composable, pattern: str) -> tuple[sql.Composable, list[object]]:
    starts = pattern.startswith("*")
    ends = pattern.endswith("*") and len(pattern) > 1
    core = pattern[1 if starts else 0 : -1 if ends else None]
    if not starts and not ends:
        return sql.SQL("{} = %s").format(column), [pattern]
    like = ("%" if starts else "") + _escape_like(core) + ("%" if ends else "")
    return sql.SQL("{} LIKE %s ESCAPE '\\'").format(column), [like]


def _operator(key: str, wanted: str) -> tuple[sql.Composable, list[object]]:
    for op in _OPERATORS:
        if not key.endswith(op):
            continue
        base = key[: -len(op)]
        text = sql.SQL("(attributes ->> %s)")
        escaped = _escape_like(wanted)
        if op in ("_suffix", "_name"):  # filters_match checks the region code before a name
            test, value = sql.SQL("{} LIKE %s ESCAPE '\\'").format(text), "%" + escaped
        elif op == "_isuffix":
            text = sql.SQL("lower(attributes ->> %s)")
            test, value = sql.SQL("{} LIKE %s ESCAPE '\\'").format(text), "%" + escaped.lower()
        elif op == "_prefix":
            test, value = sql.SQL("{} LIKE %s ESCAPE '\\'").format(text), escaped + "%"
        elif op == "_not_contains":
            parts = [f"%{_escape_like(part)}%" for part in wanted.split("|")]
            each = sql.SQL("{} NOT LIKE %s ESCAPE '\\'").format(text)
            tests = sql.SQL(" AND ").join([each] * len(parts))
            values = [found for part in parts for found in (base, part)]
            return sql.SQL("(attributes ? %s AND {})").format(tests), [base, *values]
        else:
            test, value = sql.SQL("{} LIKE %s ESCAPE '\\'").format(text), f"%{escaped}%"
        return sql.SQL("(attributes ? %s AND {})").format(test), [base, base, value]
    return sql.SQL("FALSE"), []


def filter_condition(key: str, wanted: str) -> tuple[sql.Composable, list[object]]:
    """Return a SQL condition on ``attributes`` equivalent to one ``filters_match`` filter.

    Args:
        key: The filter key.
        wanted: The wanted value.

    Returns:
        The condition and its parameters, in order.
    """
    if "*" not in wanted and not key.endswith(_OPERATORS):
        return sql.SQL("(attributes ->> {}) = %s").format(sql.Literal(key)), [wanted]
    wild, wild_params = _wildcard(sql.SQL("(attributes ->> %s)"), wanted)
    op, op_params = _operator(key, wanted)
    condition = sql.SQL("(CASE WHEN attributes ? %s THEN {} ELSE {} END)").format(wild, op)
    return condition, [key, key, *wild_params, *op_params]


def find_statement(snapshot: str, query: PriceQuery) -> tuple[sql.Composed, list[object]]:
    """Return the SQL that reads the rows of ``snapshot`` that may match ``query``.

    Every row it returns is still checked with ``filters_match``.

    Args:
        snapshot: The snapshot id.
        query: The price query.

    Returns:
        The statement and its parameters, in order.
    """
    conditions: list[sql.Composable] = [
        sql.SQL("snapshot_id = %s"),
        sql.SQL("provider = %s"),
        sql.SQL("service = %s"),
        sql.SQL("region = %s"),
        sql.SQL("term = %s"),
    ]
    params: list[object] = [snapshot, query.provider, query.service, query.region, query.term]
    if query.unit is not None:
        conditions.append(sql.SQL("unit = %s"))
        params.append(query.unit)
    for name, wanted in sorted(query.filters.items()):
        condition, extra = filter_condition(name, wanted)
        conditions.append(condition)
        params.extend(extra)
    statement = sql.SQL(
        "SELECT sku, unit, usd_per_unit, tier_start, tier_end, attributes FROM prices "
        "WHERE {} ORDER BY sku, unit, tier_start NULLS FIRST, id"
    ).format(sql.SQL(" AND ").join(conditions))
    return statement, params


def _aws_spec_service(instance_type: str) -> str:
    for prefix, service in _AWS_SPEC_SERVICES.items():
        if instance_type.startswith(prefix):
            return service
    return "AmazonEC2"


def _first_number(text: str | None) -> float | None:
    if not text:
        return None
    match = _NUMBER.search(text.replace(",", ""))
    return float(match.group(1)) if match else None


def aws_instance_spec(attributes: Mapping[str, str]) -> InstanceSpec | None:
    """Read an instance size from the attributes of an AWS EC2 price row.

    Network and EBS figures given as "Up to ..." are burst limits, not sustained capacity, so
    they are reported as unknown.
    """
    vcpu = _first_number(attributes.get("vcpu"))
    memory = _first_number(attributes.get("memory"))
    if vcpu is None or memory is None:
        return None

    def sustained(name: str) -> float | None:
        value = attributes.get(name, "")
        return None if value.lower().startswith("up to") else _first_number(value)

    return InstanceSpec(
        vcpu=int(vcpu),
        memory_gib=memory,
        network_gbps=sustained("networkPerformance"),
        ebs_mbps=sustained("dedicatedEbsThroughput"),
    )


class PgPriceSource:
    """A :class:`~stackweight.pricing.source.PriceSource` over PostgreSQL.

    One connection, used under a lock, so an instance can be shared by worker threads.
    Query results and AWS instance sizes are kept in LRU caches keyed by snapshot, so a load
    sweep that asks for the same size at every point reads it once; the active snapshot
    of each provider is re-read after ``snapshot_ttl_seconds``, so a newly activated snapshot
    is picked up without a restart.

    Rows are streamed from the server in chunks and checked one by one, so a query that
    reaches many rows (a whole region's EC2 prices is about 270,000 rows, several GB as
    Python objects) never holds them all in memory. The result cache is bounded by entries
    and by price points, since every point carries its row's attributes.

    Args:
        dsn: A ``postgresql://`` connection string.
        cache_size: Most query results kept.
        cache_points: Most price points kept in the result cache, over all results; a result
            with more points than this is returned but not kept.
        snapshot_ttl_seconds: How long an active snapshot id is trusted.
        pinned: Snapshots to read instead of the active one, by provider. A provider that is
            not named, or whose snapshot has been deleted, is read from its active one.
        connect: Opens a connection; tests can pass their own.
    """

    def __init__(
        self,
        dsn: str,
        *,
        cache_size: int = 4096,
        cache_points: int = DEFAULT_CACHE_POINTS,
        snapshot_ttl_seconds: float = 30.0,
        pinned: Mapping[str, str] | None = None,
        connect: Connect | None = None,
    ) -> None:
        """Keep the settings; the connection opens on first use."""
        self._pinned = dict(pinned or {})
        self._connect: Connect = connect or (lambda: psycopg.connect(dsn, autocommit=True))
        self._conn: psycopg.Connection[Any] | None = None
        self._lock = threading.RLock()
        self._cache: OrderedDict[tuple[str, str], tuple[PricePoint, ...]] = OrderedDict()
        self._cache_size = cache_size
        self._cache_points = cache_points
        self._cached_points = 0
        self._ttl = snapshot_ttl_seconds
        self._snapshots: dict[str, tuple[float, str]] = {}
        self._specs: OrderedDict[tuple[str, str, str], InstanceSpec | None] = OrderedDict()

    def at(self, snapshots: Mapping[str, str]) -> PgPriceSource:
        """Return a source that reads these snapshots while they exist.

        The result has a connection and caches of its own, or is this source when it already
        reads all of them.
        """
        wanted = {p: s for p, s in snapshots.items() if s != NO_SNAPSHOT}
        if all(self.snapshot_id(p) == s for p, s in wanted.items()):
            return self
        return PgPriceSource("", pinned=wanted, connect=self._connect, snapshot_ttl_seconds=600)

    def close(self) -> None:
        """Close the connection."""
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def clear_cache(self) -> None:
        """Forget cached results and snapshot ids."""
        with self._lock:
            self._cache.clear()
            self._cached_points = 0
            self._snapshots.clear()
            self._specs.clear()

    def _execute(
        self, query: sql.SQL | sql.Composed, params: list[object]
    ) -> list[tuple[Any, ...]]:
        with self._lock:
            kept = self._conn is not None and not self._conn.closed and not self._conn.broken
            try:
                return self._fetch(query, params)
            except psycopg.OperationalError:
                # PostgreSQL was restarted since the last query, which only the next one notices.
                if not kept or self._conn is None or not self._conn.broken:
                    raise
            return self._fetch(query, params)

    def _fetch(self, query: sql.SQL | sql.Composed, params: list[object]) -> list[tuple[Any, ...]]:
        if self._conn is None or self._conn.closed or self._conn.broken:
            self._conn = self._connect()
        with self._conn.cursor() as cur:
            cur.execute(query, params)
            return list(cur.fetchall())

    def _stream(
        self, query: sql.SQL | sql.Composed, params: list[object]
    ) -> Iterator[tuple[Any, ...]]:
        """Yield the rows of ``query`` a chunk at a time; call it with the lock held."""
        if self._conn is None or self._conn.closed or self._conn.broken:
            self._conn = self._connect()
        with self._conn.cursor() as cur:
            size = _STREAM_CHUNK if psycopg.capabilities.has_stream_chunked() else 1
            yield from cur.stream(query, params, size=size)

    def snapshot_id(self, provider: str) -> str:
        """Return the id of the provider's active snapshot, or ``"none"``."""
        with self._lock:
            cached = self._snapshots.get(provider)
            now = time.monotonic()
            if cached is not None and now - cached[0] < self._ttl:
                return cached[1]
            rows = self._execute(
                sql.SQL(
                    "SELECT id FROM price_snapshots WHERE provider = %s "
                    "AND (status = 'active' OR (status = 'superseded' AND id::text = %s)) "
                    "ORDER BY (id::text = %s) DESC, activated_at DESC NULLS LAST LIMIT 1"
                ),
                [provider, self._pinned.get(provider, ""), self._pinned.get(provider, "")],
            )
            found = str(rows[0][0]) if rows else NO_SNAPSHOT
            self._snapshots[provider] = (now, found)
            return found

    def find(self, query: PriceQuery) -> list[PricePoint]:
        """Return the active snapshot's prices matching ``query`` in its region only."""
        snapshot = self.snapshot_id(query.provider)
        if snapshot == NO_SNAPSHOT:
            return []
        key = (snapshot, query.model_dump_json())
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                return list(hit)
            points = tuple(self._query(snapshot, query))
            self._keep(key, points)
            return list(points)

    def _keep(self, key: tuple[str, str], points: tuple[PricePoint, ...]) -> None:
        """Cache one result, evicting the oldest until both bounds hold."""
        if len(points) > self._cache_points:
            return
        self._cache[key] = points
        self._cached_points += len(points)
        while len(self._cache) > self._cache_size or self._cached_points > self._cache_points:
            _, dropped = self._cache.popitem(last=False)
            self._cached_points -= len(dropped)

    def _query(self, snapshot: str, query: PriceQuery) -> list[PricePoint]:
        statement, params = find_statement(snapshot, query)
        points = []
        for sku, unit, usd, start, end, attributes in self._stream(statement, params):
            attrs = {str(k): str(v) for k, v in (attributes or {}).items()}
            if not filters_match(attrs, query.filters):
                continue
            points.append(
                PricePoint(
                    sku=sku,
                    usd_per_unit=usd,
                    unit=unit,
                    tier_start=start if start is not None else Decimal(0),
                    tier_end=end,
                    attributes=attrs,
                    snapshot_id=snapshot,
                )
            )
        return points

    def has_service(self, provider: str, service: str | None) -> bool:
        """Return whether the active snapshot has any price of ``service``, or is there at all."""
        snapshot = self.snapshot_id(provider)
        if snapshot == NO_SNAPSHOT or service is None:
            return snapshot != NO_SNAPSHOT
        found = self._execute(
            sql.SQL("SELECT 1 FROM prices WHERE snapshot_id = %s AND service = %s LIMIT 1"),
            [snapshot, service],
        )
        return bool(found)

    def attribute_values(
        self,
        provider: str,
        service: str,
        key: str,
        *,
        region: str | None,
        filters: Mapping[str, str],
        limit: int,
    ) -> list[str]:
        """Return the distinct values of one price attribute in the active snapshot.

        Args:
            provider: The provider.
            service: The service code, such as ``AmazonEC2``.
            key: The price attribute, such as ``instanceType``; ``region`` lists regions.
            region: Only rows of this region, when given.
            filters: Other attributes the rows must match, as in a price query.
            limit: Most values returned.

        Returns:
            The values, sorted; empty when the provider has no active snapshot.
        """
        snapshot = self.snapshot_id(provider)
        if snapshot == NO_SNAPSHOT:
            return []
        conditions: list[sql.Composable] = [
            sql.SQL("snapshot_id = %s"),
            sql.SQL("provider = %s"),
            sql.SQL("service = %s"),
        ]
        params: list[object] = [snapshot, provider, service]
        if key == "region":
            column: sql.Composable = sql.SQL("region")
            select_params: list[object] = []
        else:
            column = sql.SQL("(attributes ->> %s)")
            select_params = [key]
            conditions.append(sql.SQL("attributes ? %s"))
            params.append(key)
        if region is not None:
            conditions.append(sql.SQL("region = %s"))
            params.append(region)
        for name, wanted in sorted(filters.items()):
            condition, extra = filter_condition(name, wanted)
            conditions.append(condition)
            params.extend(extra)
        statement = sql.SQL(
            "SELECT DISTINCT {} AS value FROM prices WHERE {} ORDER BY value LIMIT %s"
        ).format(column, sql.SQL(" AND ").join(conditions))
        rows = self._execute(statement, [*select_params, *params, limit])
        return [str(value) for (value,) in rows if value]

    def instance_spec(self, provider: str, instance_type: str, region: str) -> InstanceSpec | None:
        """Return the published size of an instance type.

        AWS sizes come from the attributes of the EC2, RDS or ElastiCache price rows for
        ``region``. Azure and GCP price
        lists carry no machine sizes, so theirs come from the published size files shipped
        with the core package (:func:`~stackweight.pricing.published_specs.published_spec`);
        they do not depend on the region or on a price snapshot. Other providers, and names
        no source lists, give ``None``.
        """
        if provider in PUBLISHED_PROVIDERS:
            return published_spec(provider, instance_type)
        if provider != "aws":
            return None
        snapshot = self.snapshot_id(provider)
        if snapshot == NO_SNAPSHOT:
            return None
        key = (snapshot, instance_type, region)
        with self._lock:
            if key in self._specs:
                self._specs.move_to_end(key)
                return self._specs[key]
            spec = self._aws_spec(snapshot, instance_type, region)
            self._specs[key] = spec
            if len(self._specs) > self._cache_size:
                self._specs.popitem(last=False)
            return spec

    def _aws_spec(self, snapshot: str, instance_type: str, region: str) -> InstanceSpec | None:
        rows = self._execute(
            sql.SQL(
                "SELECT attributes FROM prices WHERE snapshot_id = %s AND provider = 'aws' "
                "AND service = %s AND region = %s AND (attributes ->> 'instanceType') = %s "
                "ORDER BY sku LIMIT 1"
            ),
            [snapshot, _aws_spec_service(instance_type), region, instance_type],
        )
        if not rows:
            return None
        return aws_instance_spec({str(k): str(v) for k, v in (rows[0][0] or {}).items()})
