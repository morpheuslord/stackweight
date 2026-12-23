"""A price source backed by the ``prices`` table, for the estimate engine.

Synchronous (psycopg 3), because the estimate engine is synchronous and runs in worker
threads. Only rows of each provider's ``active`` snapshot are read. Attribute filters match
exactly as :func:`stackweight.pricing.matcher.filters_match` describes: exact keys are
pushed down as a JSONB containment test (served by the GIN index), wildcard and operator keys
as ``LIKE`` tests, and every returned row is checked again with ``filters_match``.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Any, Final

import psycopg
from psycopg import sql

from stackweight.pricing.matcher import filters_match
from stackweight.pricing.published_specs import PUBLISHED_PROVIDERS, published_spec
from stackweight.pricing.source import InstanceSpec, PricePoint, PriceQuery

__all__ = ["NO_SNAPSHOT", "PgPriceSource", "filter_condition"]

NO_SNAPSHOT: Final = "none"
"""Snapshot id reported for a provider with no active snapshot."""

_OPERATORS: Final = ("_not_contains", "_isuffix", "_suffix", "_prefix", "_contains")
_NUMBER = re.compile(r"(\d+(?:\.\d+)?)")
_AWS_SPEC_SERVICE: Final = "AmazonEC2"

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
        if op == "_suffix":
            test, value = sql.SQL("{} LIKE %s ESCAPE '\\'").format(text), "%" + escaped
        elif op == "_isuffix":
            text = sql.SQL("lower(attributes ->> %s)")
            test, value = sql.SQL("{} LIKE %s ESCAPE '\\'").format(text), "%" + escaped.lower()
        elif op == "_prefix":
            test, value = sql.SQL("{} LIKE %s ESCAPE '\\'").format(text), escaped + "%"
        elif op == "_not_contains":
            test, value = sql.SQL("{} NOT LIKE %s ESCAPE '\\'").format(text), f"%{escaped}%"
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
        return sql.SQL("attributes @> %s::jsonb"), [json.dumps({key: wanted})]
    wild, wild_params = _wildcard(sql.SQL("(attributes ->> %s)"), wanted)
    op, op_params = _operator(key, wanted)
    condition = sql.SQL("(CASE WHEN attributes ? %s THEN {} ELSE {} END)").format(wild, op)
    return condition, [key, key, *wild_params, *op_params]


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
    Query results are kept in an LRU cache keyed by snapshot and query; the active snapshot
    of each provider is re-read after ``snapshot_ttl_seconds``, so a newly activated snapshot
    is picked up without a restart.

    Args:
        dsn: A ``postgresql://`` connection string.
        cache_size: Most query results kept.
        snapshot_ttl_seconds: How long an active snapshot id is trusted.
        connect: Opens a connection; tests can pass their own.
    """

    def __init__(
        self,
        dsn: str,
        *,
        cache_size: int = 4096,
        snapshot_ttl_seconds: float = 30.0,
        connect: Connect | None = None,
    ) -> None:
        """Keep the settings; the connection opens on first use."""
        self._connect: Connect = connect or (lambda: psycopg.connect(dsn, autocommit=True))
        self._conn: psycopg.Connection[Any] | None = None
        self._lock = threading.RLock()
        self._cache: OrderedDict[tuple[str, str], tuple[PricePoint, ...]] = OrderedDict()
        self._cache_size = cache_size
        self._ttl = snapshot_ttl_seconds
        self._snapshots: dict[str, tuple[float, str]] = {}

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
            self._snapshots.clear()

    def _execute(
        self, query: sql.SQL | sql.Composed, params: list[object]
    ) -> list[tuple[Any, ...]]:
        with self._lock:
            if self._conn is None or self._conn.closed or self._conn.broken:
                self._conn = self._connect()
            with self._conn.cursor() as cur:
                cur.execute(query, params)
                return list(cur.fetchall())

    def snapshot_id(self, provider: str) -> str:
        """Return the id of the provider's active snapshot, or ``"none"``."""
        with self._lock:
            cached = self._snapshots.get(provider)
            now = time.monotonic()
            if cached is not None and now - cached[0] < self._ttl:
                return cached[1]
            rows = self._execute(
                sql.SQL(
                    "SELECT id FROM price_snapshots WHERE provider = %s AND status = 'active' "
                    "ORDER BY activated_at DESC NULLS LAST LIMIT 1"
                ),
                [provider],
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
            self._cache[key] = points
            if len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
            return list(points)

    def _query(self, snapshot: str, query: PriceQuery) -> list[PricePoint]:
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
        points = []
        for sku, unit, usd, start, end, attributes in self._execute(statement, params):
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

        AWS sizes come from the EC2 price rows' attributes for ``region``. Azure and GCP price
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
        rows = self._execute(
            sql.SQL(
                "SELECT attributes FROM prices WHERE snapshot_id = %s AND provider = 'aws' "
                "AND service = %s AND region = %s AND attributes @> %s::jsonb "
                "ORDER BY sku LIMIT 1"
            ),
            [snapshot, _AWS_SPEC_SERVICE, region, json.dumps({"instanceType": instance_type})],
        )
        if not rows:
            return None
        return aws_instance_spec({str(k): str(v) for k, v in (rows[0][0] or {}).items()})
