"""Usage the estimate engine derives from other figures before pricing.

The load engine and the figures entered by hand give usage per resource. Some charges need a
figure that follows from several of them, or from a setting of the scenario, so the engine
fills it in before pricing (:func:`derive_usage`). A figure already given is never replaced,
except that stored data grows from the figure given.

- **Stored data grows.** A resource that keeps what users store (``bytes_stored``
  operations) has ``stored_bytes_growth_per_month`` from the load. In month N of the stack
  (:attr:`UsageContext.month`, 1 by default) it holds its starting figure (``stored_bytes``
  from the definitions or entered by hand, else nothing) plus N months of growth.
- **Logs are kept for their retention.** A CloudWatch log group with no
  ``log_stored_bytes`` stores what it ingests each month for as many months as its
  ``retention_in_days`` keeps (for ever when 0), up to month N, compressed to
  :data:`LOG_COMPRESSION_RATIO` of the ingested size. The ratio is an assumption.
- **Backups beyond the free allowance.** An RDS instance or Aurora cluster with no
  ``backup_stored_bytes`` keeps a full copy of its storage plus each day's changed data
  (its ``changed_bytes_per_month`` from the load) for its ``backup_retention_period``.
  AWS gives free backup storage up to the database storage provisioned in the region, so
  only what the region's backups need beyond that is charged, shared in proportion to each
  one's need. The full copy is assumed to be the whole provisioned storage.
- **Serverless time.** A function with no ``avg_duration_ms`` gets the load's
  ``invocation_ms_per_month`` (its invocations times each action's ``latency_ms``, or the
  ``function_ms`` routed to it) divided by its invocations. A Cloud Run service with no
  ``instance_seconds_per_month`` bills instance time while it serves requests: the load's
  ``request_ms_per_month`` shared by the requests one instance serves at once, assumed to be
  :data:`CLOUD_RUN_PACKING` of its ``max_instance_request_concurrency`` (80 by default).
- **Load balancer capacity units per hour.** AWS bills each hour on that hour's largest
  dimension (new connections, active connections, GB processed, rule evaluations), so an
  application or network load balancer gets ``lcu_hours_per_month`` summed over the 24 hours
  of the time profile (:attr:`UsageContext.time_profile`): figures from the load follow the
  hour's multiplier, figures given by hand (:attr:`UsageContext.fixed`) stay as given. With
  no ``new_connections_per_s``, the load's requests open one new connection per
  ``1 / NEW_CONNECTION_RATIO`` requests (keep-alive; an assumption).
- **Viewer geography.** When the definitions or the scenario say where viewers are
  (:attr:`UsageContext.viewers`), each CDN distribution gets ``viewer_share_home`` (the share
  served by the edge geography near its region) and ``viewer_share_<geography>`` for each
  other geography with viewers, so data out, requests and data sent to the origin are priced
  per geography. Without the setting every viewer is near the region.

Figures that rest on an assumption (log compression, backup size) are returned in
:attr:`DerivedUsage.assumed`, so the line items that read them show an assumed input.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from stackweight.catalog.activation import plain_value
from stackweight.estimate.inputs import EstimateGraph
from stackweight.estimate.model import UsageMap
from stackweight.models.resource import Resource
from stackweight.models.values import Unknown
from stackweight.pricing.edge import VIEWER_GEOGRAPHIES, edge_geography

__all__ = [
    "BACKUP_KEY",
    "CHANGED_KEY",
    "CLOUD_RUN_PACKING",
    "DAYS_PER_MONTH",
    "DEFAULT_BACKUP_RETENTION_DAYS",
    "DURATION_KEY",
    "EDGE_TYPES",
    "GROWTH_KEY",
    "HOME_SHARE_KEY",
    "LCU_KEY",
    "LOG_COMPRESSION_RATIO",
    "NEW_CONNECTION_RATIO",
    "REQUEST_BILLED_TYPES",
    "SERVING_KEY",
    "DerivedUsage",
    "UsageContext",
    "derive_usage",
    "share_key",
]

GROWTH_KEY: Final = "stored_bytes_growth_per_month"
"""Bytes a resource keeps more each month (the ``bytes_stored`` operations it handles)."""
CHANGED_KEY: Final = "changed_bytes_per_month"
"""Bytes written to a database each month (its ``db_write`` calls): its changed data."""
STORED_KEY: Final = "stored_bytes"
LOG_STORED_KEY: Final = "log_stored_bytes"
LOG_INGESTED_KEY: Final = "log_bytes_ingested_per_month"
BACKUP_KEY: Final = "backup_stored_bytes"
HOME_SHARE_KEY: Final = "viewer_share_home"
DURATION_KEY: Final = "invocation_ms_per_month"
"""Milliseconds a function runs each month, from the load."""
SERVING_KEY: Final = "request_ms_per_month"
"""Milliseconds of requests a request-billed service serves each month, from the load."""
REQUEST_BILLED_TYPES: Final = frozenset({"google_cloud_run_v2_service"})
"""Services billed for instance time while they serve requests."""
_INVOCATION_KEYS: Final = ("invocations_per_month", "executions_per_month")
CLOUD_RUN_PACKING: Final = 0.25
"""Share of its maximum concurrency a Cloud Run instance is assumed to serve at once.

Instances rarely run full: traffic arrives unevenly and new instances start before old ones
fill. Give ``instance_seconds_per_month`` from the billable instance time metric when known.
"""
_DEFAULT_CONCURRENCY: Final = 80
LCU_KEY: Final = "lcu_hours_per_month"
NEW_CONNECTIONS_KEY: Final = "new_connections_per_s"
LB_REQUESTS_KEY: Final = "requests_per_month"
NEW_CONNECTION_RATIO: Final = 0.1
"""New connections per request at a load balancer: clients and CDNs keep connections open."""
_HOURS_PER_MONTH: Final = 730.0
_SECONDS_PER_MONTH: Final = _HOURS_PER_MONTH * 3600
_GB_HOUR: Final = 1024**3 * _HOURS_PER_MONTH
_CAPACITY_UNITS: Final[dict[str, tuple[tuple[str, float], ...]]] = {
    "application": (
        ("new_connections_per_s", 25.0),
        ("active_connections", 3000.0),
        ("bytes_processed_per_month", _GB_HOUR),
        ("rule_evaluations_per_s", 1000.0),
    ),
    "network": (
        ("new_connections_per_s", 800.0),
        ("active_connections", 100000.0),
        ("bytes_processed_per_month", _GB_HOUR),
    ),
}
"""Per load balancer type: each dimension's usage key and what one capacity unit covers."""

EDGE_TYPES: Final = frozenset({"aws_cloudfront_distribution"})
"""CDN types whose prices depend on where viewers are."""
LOG_TYPES: Final = frozenset({"aws_cloudwatch_log_group"})
"""Log stores whose archived size follows ingestion and retention."""
_DB_INSTANCE: Final = "aws_db_instance"
_DB_CLUSTER: Final = "aws_rds_cluster"

LOG_COMPRESSION_RATIO: Final = 0.15
"""Archived CloudWatch logs are stored compressed; assumed 15% of the ingested size.

Text logs compress about six to eight times with gzip; JSON logs with repeated keys
compress more. Give ``log_stored_bytes`` when the real figure is known.
"""
DAYS_PER_MONTH: Final = 365 / 12
DEFAULT_BACKUP_RETENTION_DAYS: Final = 1
"""RDS keeps automated backups one day when the code does not say (the API default)."""
_GIB: Final = 1024**3


def share_key(geography: str) -> str:
    """Return the usage key holding the viewer share of ``geography``."""
    return f"viewer_share_{geography}"


@dataclass(frozen=True, slots=True)
class UsageContext:
    """Settings that derived usage reads.

    Attributes:
        month: Which month of the stack's life is priced, from 1.
        viewers: Share of viewers per geography (see
            :data:`~stackweight.pricing.edge.VIEWER_GEOGRAPHIES`), adding up to 1; ``None``
            when they are near each distribution's region.
        time_profile: 24 hourly multipliers of average load; ``None`` for a flat day.
        fixed: ``(address, key)`` figures given by hand or in the definitions, which do not
            follow the load hour by hour.
    """

    month: int = 1
    viewers: Mapping[str, float] | None = None
    time_profile: tuple[float, ...] | None = None
    fixed: frozenset[tuple[str, str]] = frozenset()


@dataclass(frozen=True, slots=True)
class DerivedUsage:
    """Usage with the derived figures, and the ``(address, key)`` pairs that are assumed."""

    usage: UsageMap
    assumed: frozenset[tuple[str, str]] = field(default_factory=frozenset)


def derive_usage(graph: EstimateGraph, usage: UsageMap, context: UsageContext) -> DerivedUsage:
    """Return ``usage`` with the derived figures added (see the module docstring)."""
    out = {address: dict(keys) for address, keys in usage.items()}
    assumed: set[tuple[str, str]] = set()
    _growth(out, context.month)
    _logs(graph, out, context.month, assumed)
    _backups(graph, out, assumed)
    _serverless(graph, out, assumed)
    _capacity_units(graph, out, context, assumed)
    if context.viewers:
        _viewer_shares(graph, out, context.viewers)
    return DerivedUsage(usage=out, assumed=frozenset(assumed))


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _attr(resource: Resource, name: str) -> object:
    value = resource.attributes.get(name)
    return plain_value(value) if value is not None else None


def _growth(usage: UsageMap, month: int) -> None:
    for figures in usage.values():
        growth = _number(figures.pop(GROWTH_KEY, None))
        if not growth:
            continue
        start = figures.get(STORED_KEY, 0.0)
        if isinstance(start, Unknown):
            continue
        figures[STORED_KEY] = start + growth * month


def _logs(graph: EstimateGraph, usage: UsageMap, month: int, assumed: set[tuple[str, str]]) -> None:
    for address, resource in graph.resources.items():
        if resource.type not in LOG_TYPES or resource.mode == "data":
            continue
        figures = usage.get(address)
        if figures is None or LOG_STORED_KEY in figures:
            continue
        ingested = _number(figures.get(LOG_INGESTED_KEY))
        days = _number(_attr(resource, "retention_in_days"))
        if ingested is None or days is None:
            continue
        months = float(month) if days <= 0 else min(float(month), days / DAYS_PER_MONTH)
        figures[LOG_STORED_KEY] = ingested * months * LOG_COMPRESSION_RATIO
        assumed.add((address, LOG_STORED_KEY))


def _backups(graph: EstimateGraph, usage: UsageMap, assumed: set[tuple[str, str]]) -> None:
    pools: dict[str, tuple[float, dict[str, float]]] = {}
    for address, resource in sorted(graph.resources.items()):
        if resource.type not in (_DB_INSTANCE, _DB_CLUSTER) or resource.mode == "data":
            continue
        if resource.derived_from is not None:
            continue
        region = graph.region_of(address)
        figures = usage.get(address, {})
        storage = _provisioned(resource, figures)
        if region is None or storage is None or BACKUP_KEY in figures:
            # A figure given by hand is what is charged; that database stays out of the pool.
            continue
        retention = _retention(resource)
        need = 0.0
        if retention > 0:
            changed = _number(figures.get(CHANGED_KEY)) or 0.0
            need = storage + changed / DAYS_PER_MONTH * retention
        allowance, needs = pools.get(region, (0.0, {}))
        needs[address] = need
        pools[region] = (allowance + storage, needs)
    for allowance, needs in pools.values():
        total = sum(needs.values())
        charged = max(0.0, total - allowance)
        for address, need in needs.items():
            share = charged * need / total if total > 0 else 0.0
            usage.setdefault(address, {})[BACKUP_KEY] = share
            assumed.add((address, BACKUP_KEY))


def _provisioned(resource: Resource, figures: Mapping[str, object]) -> float | None:
    """Return the database storage in bytes that counts towards the free backup allowance."""
    if resource.type == _DB_CLUSTER:
        return _number(figures.get(STORED_KEY))
    gib = _number(_attr(resource, "allocated_storage"))
    return gib * _GIB if gib is not None else None


def _retention(resource: Resource) -> float:
    days = _number(_attr(resource, "backup_retention_period"))
    if days is not None:
        return days
    if resource.type == _DB_INSTANCE and _attr(resource, "replicate_source_db") is not None:
        return 0.0
    return float(DEFAULT_BACKUP_RETENTION_DAYS)


def _serverless(graph: EstimateGraph, usage: UsageMap, assumed: set[tuple[str, str]]) -> None:
    for address, figures in usage.items():
        duration = _number(figures.pop(DURATION_KEY, None))
        serving = _number(figures.pop(SERVING_KEY, None))
        if duration and "avg_duration_ms" not in figures:
            calls = next((_number(figures.get(k)) for k in _INVOCATION_KEYS if k in figures), None)
            if calls:
                figures["avg_duration_ms"] = duration / calls
        resource = graph.resources.get(address)
        if serving and resource is not None and "instance_seconds_per_month" not in figures:
            concurrency = _number(_template_value(resource, "max_instance_request_concurrency"))
            at_once = max(1.0, (concurrency or _DEFAULT_CONCURRENCY) * CLOUD_RUN_PACKING)
            figures["instance_seconds_per_month"] = serving / 1000 / at_once
            assumed.add((address, "instance_seconds_per_month"))


def _capacity_units(
    graph: EstimateGraph, usage: UsageMap, context: UsageContext, assumed: set[tuple[str, str]]
) -> None:
    profile = context.time_profile or (1.0,) * 24
    for address, resource in graph.resources.items():
        dimensions = _CAPACITY_UNITS.get(str(_attr(resource, "load_balancer_type")))
        if resource.type != "aws_lb" or dimensions is None:
            continue
        figures = usage.get(address)
        if figures is None:
            continue
        requests = _number(figures.get(LB_REQUESTS_KEY))
        if NEW_CONNECTIONS_KEY not in figures and requests is not None:
            figures[NEW_CONNECTIONS_KEY] = requests / _SECONDS_PER_MONTH * NEW_CONNECTION_RATIO
            assumed.add((address, NEW_CONNECTIONS_KEY))
        values = [(_number(figures.get(key)), per_unit, key) for key, per_unit in dimensions]
        if LCU_KEY in figures or any(v is None for v, _, _ in values):
            continue
        hours = math.fsum(
            max(
                (value or 0.0) / per_unit * (1.0 if (address, key) in context.fixed else scale)
                for value, per_unit, key in values
            )
            for scale in profile
        )
        # Rounded to a millionth of a unit hour, so a flat day gives the monthly figure exactly.
        figures[LCU_KEY] = round(hours * _HOURS_PER_MONTH / len(profile), 6)
        if any((address, key) in assumed for _, _, key in values):
            assumed.add((address, LCU_KEY))


def _template_value(resource: Resource, name: str) -> object:
    template = _attr(resource, "template")
    if isinstance(template, list) and template and isinstance(template[0], dict):
        return template[0].get(name)
    return None


def _viewer_shares(graph: EstimateGraph, usage: UsageMap, viewers: Mapping[str, float]) -> None:
    for address, resource in graph.resources.items():
        if resource.type not in EDGE_TYPES or resource.mode == "data":
            continue
        region = graph.region_of(address)
        if region is None:
            continue
        home = edge_geography(region)
        figures = usage.setdefault(address, {})
        shares: dict[str, float] = {HOME_SHARE_KEY: 0.0}
        for name, share in viewers.items():
            if VIEWER_GEOGRAPHIES.get(name) == home:
                shares[HOME_SHARE_KEY] += share
            elif share > 0:
                shares[share_key(name)] = share
        for key, value in shares.items():
            figures.setdefault(key, value)
