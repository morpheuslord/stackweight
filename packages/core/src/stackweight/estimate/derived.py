"""Usage the estimate engine derives from other figures before pricing.

The load engine and the figures entered by hand give usage per resource. Some charges need a
figure that follows from several of them, or from a setting of the scenario, so the engine
fills it in before pricing (:func:`derive_usage`). A figure already given is never replaced,
except that stored data grows from the figure given.

- **Stored data grows.** A resource that keeps what users store (``bytes_stored``
  operations) has ``stored_bytes_growth_per_month`` from the load. In month N of the stack
  (:attr:`UsageContext.month`, 1 by default) it holds its starting figure (``stored_bytes``
  from the definitions or entered by hand, else nothing), the growth of the months before
  and half of month N's: storage is billed on the average over the month, not on what is
  there on its last day.
- **Logs are kept for their retention.** A CloudWatch log group with no
  ``log_stored_bytes`` stores what it ingests each month for as many months as its
  ``retention_in_days`` keeps (for ever when 0), on average over month N, compressed to
  :data:`LOG_COMPRESSION_RATIO` of the ingested size. The ratio is an assumption.
- **Logs are paid for once.** What a Lambda function or a flow log writes goes to one log
  group: the one its settings name, or ``/aws/lambda/<name>`` for a function. So does what
  the containers of a task or a stage of an API write. With a figure for
  what the group ingests, the function or flow log is charged nothing for it. With a figure for
  each that writes there and none for the group, the group stores that much and is charged
  nothing for taking it in; that nothing else writes there is an assumption.
- **A function that is never called** runs for no time and writes no logs.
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
  ``1 / NEW_CONNECTION_RATIO`` requests (keep-alive; an assumption), and with no
  ``active_connections`` each stays open for the idle timeout (:data:`CONNECTION_SECONDS`). With no
  ``rule_evaluations_per_s``, each request is checked against the listener rules the code
  holds beyond the first :data:`FREE_LISTENER_RULES`, which AWS does not bill.
- **Machines behind a Cloud NAT.** The gateway's hourly price counts the virtual machines that
  use it. With no ``vm_count``, the stack's machines without an address of their own are
  counted, groups and node pools by their size.
- **Burstable machines.** A machine, a database or a Kubernetes node of a T3, T3a, T4g, T8i or T9g
  size in unlimited mode pays for the vCPU hours above its baseline, on average over a day.
  With no ``cpu_credit_vcpu_hours_per_month`` they come from the CPU time the load needs. Without
  a load it is assumed to stay within the baseline, so the charge is nothing and marked as
  assumed: give the figure for a machine that runs hot.
- **Viewer geography.** When the definitions or the scenario say where viewers are
  (:attr:`UsageContext.viewers`), each CDN distribution gets ``viewer_share_home`` (the share
  served by the edge geography near its region) and ``viewer_share_<geography>`` for each
  other geography with viewers, so data out, requests and data sent to the origin are priced
  per geography. Without the setting every viewer is near the region.

Figures that rest on an assumption (log compression, backup size) are returned in
:attr:`DerivedUsage.assumed`, so the line items that read them show an assumed input.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from stackweight.catalog.activation import plain_value
from stackweight.estimate.inputs import EstimateGraph
from stackweight.estimate.model import UsageMap
from stackweight.estimate.storage_growth import STORED_KEY, grown_size
from stackweight.graph.listener_rules import LISTENER_RULES
from stackweight.models.resource import Resource
from stackweight.models.values import Unknown
from stackweight.pricing.edge import VIEWER_GEOGRAPHIES, edge_geography
from stackweight.timeline.facts import BURSTABLE_AWS, UNLIMITED_AWS, BurstableSize
from stackweight.units import HOURS_PER_MONTH, NUMBER_TEXT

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
    "UsageTargets",
    "as_number",
    "attribute",
    "derive_usage",
    "months_kept",
    "share_key",
]

GROWTH_KEY: Final = "stored_bytes_growth_per_month"
"""Bytes a resource keeps more each month (the ``bytes_stored`` operations it handles)."""
CHANGED_KEY: Final = "changed_bytes_per_month"
"""Bytes written to a database each month (its ``db_write`` calls): its changed data."""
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
ACTIVE_CONNECTIONS_KEY: Final = "active_connections"
CONNECTION_SECONDS: Final[dict[str, float]] = {"application": 60, "gateway": 350, "network": 350}
"""How long a connection counts as active: the idle timeout a load balancer starts with."""
RULES_KEY: Final = "rule_evaluations_per_s"
FREE_LISTENER_RULES: Final = 10
"""Listener rules a load balancer checks each request against without charge."""
_GIB: Final = 1024**3
_BYTES_KEY: Final = "bytes_processed_per_month"
VM_COUNT_KEY: Final = "vm_count"
CREDITS_KEY: Final = "cpu_credit_vcpu_hours_per_month"
CPU_KEY: Final = "cpu_ms_per_s"
_MACHINE_GROUPS: Final = frozenset(
    {
        "google_compute_instance_group_manager",
        "google_compute_region_instance_group_manager",
    }
)
_CAPACITY_UNITS: Final[dict[str, tuple[tuple[str, float], ...]]] = {
    "application": (
        ("new_connections_per_s", 25.0),
        ("active_connections", 3000.0),
        (_BYTES_KEY, float(_GIB)),
        (RULES_KEY, 1000.0),
    ),
    "gateway": (
        ("new_connections_per_s", 600.0),
        ("active_connections", 60000.0),
        (_BYTES_KEY, float(_GIB)),
    ),
    "network": (
        ("new_connections_per_s", 800.0),
        ("active_connections", 100000.0),
        (_BYTES_KEY, float(_GIB)),
    ),
}
"""Per load balancer type: each dimension's usage key and what one capacity unit covers (bytes
per hour for the bytes of a month)."""

EDGE_TYPES: Final = frozenset(
    {"aws_cloudfront_distribution", "aws_cloudfront_multitenant_distribution"}
)
"""CDN types whose prices depend on where viewers are."""
LOG_TYPES: Final = frozenset({"aws_cloudwatch_log_group"})
"""Log stores whose archived size follows ingestion and retention."""
_DB_INSTANCE: Final = "aws_db_instance"
_DATABASES: Final = frozenset({"aws_db_instance", "aws_rds_cluster_instance"})
_DB_CLUSTER: Final = "aws_rds_cluster"

_FUNCTION: Final = "aws_lambda_function"
_FLOW_LOG: Final = "aws_flow_log"
_LOG_WRITERS: Final = frozenset(
    {
        _FUNCTION,
        _FLOW_LOG,
        "aws_ecs_task_definition",
        "aws_api_gateway_stage",
        "aws_eks_cluster",
        "aws_db_instance",
        "aws_rds_cluster",
    }
)
"""What pays for the logs it sends itself, so that its log group does not."""
_NAMED_GROUPS: Final = {
    "aws_eks_cluster": ("enabled_cluster_log_types", "name", "/aws/eks/{name}/cluster"),
    "aws_db_instance": (
        "enabled_cloudwatch_logs_exports",
        "identifier",
        "/aws/rds/instance/{name}/{kind}",
    ),
    "aws_rds_cluster": (
        "enabled_cloudwatch_logs_exports",
        "cluster_identifier",
        "/aws/rds/cluster/{name}/{kind}",
    ),
}
"""What switches the logs of a service on, what names it, and the log group AWS writes to."""
_TASK_LOG_GROUP: Final = re.compile(r'"awslogs-group"\s*:\s*"([^"]+)"')
_GROUP_REFERENCE: Final = re.compile(r"\$\{(aws_cloudwatch_log_group\.[^}]+)\.(?:arn|name|id)\}")

LOG_COMPRESSION_RATIO: Final = 0.15
"""Archived CloudWatch logs are stored compressed; assumed 15% of the ingested size.

Text logs compress about six to eight times with gzip; JSON logs with repeated keys
compress more. Give ``log_stored_bytes`` when the real figure is known.
"""
DAYS_PER_MONTH: Final = 365 / 12
DEFAULT_BACKUP_RETENTION_DAYS: Final = 1
"""RDS keeps automated backups one day when the code does not say (the API default)."""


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
        steady: The part of the usage that is the same at every hour, by address and key.
        month_hours: Hours the stack runs in the month (see
            :class:`~stackweight.estimate.adjustments.PricingAdjustments`).
        requests_per_month: Requests the load brings to the stack in a month; ``None`` without
            a load.
    """

    month: int = 1
    viewers: Mapping[str, float] | None = None
    time_profile: tuple[float, ...] | None = None
    fixed: frozenset[tuple[str, str]] = frozenset()
    steady: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    month_hours: int = HOURS_PER_MONTH
    requests_per_month: float | None = None


@dataclass(frozen=True, slots=True)
class DerivedUsage:
    """Usage with the derived figures, and the ``(address, key)`` pairs that are assumed."""

    usage: UsageMap
    assumed: frozenset[tuple[str, str]] = field(default_factory=frozenset)


class UsageTargets:
    """The resources whose usage may be derived, found once per graph.

    A sweep derives usage at every point from the same graph, and few of its resources take
    part.
    """

    def __init__(self, graph: EstimateGraph) -> None:
        """Go through the graph's resources."""
        self.logs: list[tuple[str, Resource]] = []
        self.log_writers: dict[str, list[str]] = {}
        self.databases: list[tuple[str, Resource, str]] = []
        self.balancers: list[tuple[str, Resource, tuple[tuple[str, float], ...]]] = []
        self.gateways: list[str] = []
        self.machines = 0.0
        self.servers: list[str] = []
        self.burstable: list[tuple[str, BurstableSize, float]] = []
        self.edges: list[tuple[str, str]] = []
        for address, resource in graph.resources.items():
            if resource.type == "aws_lb":
                dimensions = _CAPACITY_UNITS.get(str(attribute(resource, "load_balancer_type")))
                if dimensions is not None:
                    self.balancers.append((address, resource, dimensions))
            if resource.mode != "data":
                self._add(address, resource, graph.region_of(address))
        self.databases.sort(key=lambda found: found[0])
        self._link_logs(graph)

    def _add(self, address: str, resource: Resource, region: str | None) -> None:
        kind = resource.type
        if kind in _DATABASES and resource.derived_from is None:
            self.servers.append(address)
            self._add_burstable(address, str(attribute(resource, "instance_class"))[3:], 1.0)
        elif kind == "aws_eks_node_group":
            # Its CPU time is known once the pods have a node; see :func:`node_credits`.
            self._add_burstable(address, _node_machine(resource), 1.0)
        if kind in LOG_TYPES:
            self.logs.append((address, resource))
        elif kind in (_DB_INSTANCE, _DB_CLUSTER):
            if resource.derived_from is None and region is not None:
                self.databases.append((address, resource, region))
        elif kind == "google_compute_router_nat":
            self.gateways.append(address)
        elif kind in ("aws_instance", "aws_autoscaling_group"):
            self.servers.append(address)
            size = str(attribute(resource, "instance_type"))
            self._add_burstable(address, size, _machines(resource))
        elif kind in EDGE_TYPES and region is not None:
            self.edges.append((address, region))
        self.machines += _private_machines(resource)

    def _link_logs(self, graph: EstimateGraph) -> None:
        """Find the log group of each function and flow log, where the code says which it is."""
        if not self.logs:
            return
        named: dict[tuple[str, str | None], list[str]] = {}
        for address, group in self.logs:
            key = (str(attribute(group, "name")), graph.region_of(address))
            named.setdefault(key, []).append(address)
        groups = {address for address, _ in self.logs}
        for address, resource in graph.resources.items():
            if resource.type not in _LOG_WRITERS or resource.mode == "data":
                continue
            wanted = _log_group(resource)
            if wanted is None:
                continue
            if (reference := _GROUP_REFERENCE.fullmatch(wanted)) is not None:
                # A reference is to a group of the same module.
                before = address[: address.rfind(f"{resource.type}.")]
                found = [g for g in (f"{before}{reference[1]}",) if g in groups]
            else:
                found = named.get((wanted, graph.region_of(address)), [])
            if len(found) == 1:
                self.log_writers.setdefault(found[0], []).append(address)

    def _add_burstable(self, address: str, size: str, machines: float) -> None:
        if size.startswith(UNLIMITED_AWS) and size in BURSTABLE_AWS:
            self.burstable.append((address, BURSTABLE_AWS[size], machines))


def derive_usage(
    graph: EstimateGraph,
    usage: UsageMap,
    context: UsageContext,
    targets: UsageTargets | None = None,
) -> DerivedUsage:
    """Return ``usage`` with the derived figures added (see the module docstring).

    ``targets`` are the graph's, when they are known already.
    """
    targets = targets if targets is not None else UsageTargets(graph)
    out = {address: dict(keys) for address, keys in usage.items()}
    assumed: set[tuple[str, str]] = set()
    _growth(out, context.month)
    _serverless(graph, out, assumed)
    _logs(targets, out, context.month, _paid_once(targets, out, assumed), assumed)
    _backups(targets, out, assumed)
    _capacity_units(targets, out, context, assumed)
    _nat_machines(targets, out, assumed)
    _surplus_credits(targets, out, context, assumed)
    if context.viewers:
        _viewer_shares(targets, out, context.viewers)
    return DerivedUsage(usage=out, assumed=frozenset(assumed))


def as_number(value: object) -> float | None:
    """Return a figure or a setting as a number; code may write it as text (``"7"``)."""
    if isinstance(value, str) and NUMBER_TEXT.fullmatch(value):
        return float(value)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def attribute(resource: Resource, name: str) -> object:
    """Return an attribute as a plain value, or ``None`` when the code does not set it."""
    value = resource.attributes.get(name)
    return plain_value(value) if value is not None else None


def _growth(usage: UsageMap, month: int) -> None:
    for figures in usage.values():
        growth = as_number(figures.pop(GROWTH_KEY, None))
        if not growth:
            continue
        start = figures.get(STORED_KEY, 0.0)
        if isinstance(start, Unknown):
            continue
        figures[STORED_KEY] = start + growth * months_kept(month)


def months_kept(month: int, limit: float = math.inf) -> float:
    """Return the months of steady growth that are there on average over month ``month``.

    A provider bills storage on its average over the month. What grows evenly is half a
    month's worth on average in the first month, one and a half in the second, and so on, until
    it holds ``limit`` months and the oldest part goes as the newest comes.
    """
    begin, end = float(month - 1), float(month)
    if limit <= begin:
        return limit
    if limit >= end:
        return (begin + end) / 2
    growing = limit - begin
    return growing * (begin + limit) / 2 + (1 - growing) * limit


def _log_group(resource: Resource) -> str | None:
    """Return the name of the log group a resource writes to, or the reference to it."""
    if resource.type == _FLOW_LOG:
        given = resource.attributes.get("log_destination")
        if given is None or given.value is None:
            given = resource.attributes.get("log_group_name")
        return given.value if given is not None and isinstance(given.value, str) else None
    if resource.type == "aws_ecs_task_definition":
        tasks = resource.attributes.get("container_definitions")
        text = tasks.value if tasks is not None else None
        found = _TASK_LOG_GROUP.findall(text if isinstance(text, str) else json.dumps(text))
        return found[0] if len(set(found)) == 1 else None
    if resource.type == "aws_api_gateway_stage":
        access = resource.attributes.get("access_log_settings")
        first = access.value[0] if access is not None and isinstance(access.value, list) else None
        group = first.get("destination_arn") if isinstance(first, dict) else None
        return group if isinstance(group, str) else None
    if resource.type in _NAMED_GROUPS:
        exported, name_key, group_name = _NAMED_GROUPS[resource.type]
        kinds, name = attribute(resource, exported), attribute(resource, name_key)
        if not isinstance(kinds, list) or not kinds or not isinstance(name, str):
            return None
        # A database writes each kind of log to a group of its own.
        one = "{kind}" not in group_name or len(kinds) == 1
        return group_name.format(name=name, kind=kinds[0]) if one else None
    settings = resource.attributes.get("logging_config")
    if settings is not None:
        blocks = settings.value if isinstance(settings.value, list) else [None]
        for block in blocks:
            group = block.get("log_group") if isinstance(block, dict) else ""
            if group is not None:
                return group if isinstance(group, str) and group else None
    name = attribute(resource, "function_name")
    return f"/aws/lambda/{name}" if isinstance(name, str) else None


def _paid_once(
    targets: UsageTargets, usage: UsageMap, assumed: set[tuple[str, str]]
) -> dict[str, float]:
    """Charge logs at the group or where they come from, whichever has the figure.

    Returns:
        What each group takes in that is charged where it comes from.
    """
    received: dict[str, float] = {}
    for group, writers in targets.log_writers.items():
        if LOG_INGESTED_KEY in usage.get(group, {}):
            for address in writers:
                usage.setdefault(address, {}).setdefault(LOG_INGESTED_KEY, 0.0)
            continue
        sent = [as_number(usage.get(a, {}).get(LOG_INGESTED_KEY)) for a in writers]
        known = [amount for amount in sent if amount is not None]
        if len(known) == len(sent):
            usage.setdefault(group, {})[LOG_INGESTED_KEY] = 0.0
            assumed.add((group, LOG_INGESTED_KEY))
            received[group] = sum(known)
    return received


def _logs(
    targets: UsageTargets,
    usage: UsageMap,
    month: int,
    received: Mapping[str, float],
    assumed: set[tuple[str, str]],
) -> None:
    for address, resource in targets.logs:
        figures = usage.get(address)
        if figures is None or LOG_STORED_KEY in figures:
            continue
        ingested = received.get(address, as_number(figures.get(LOG_INGESTED_KEY)))
        days = as_number(attribute(resource, "retention_in_days"))
        if ingested is None or days is None:
            continue
        months = months_kept(month, days / DAYS_PER_MONTH if days > 0 else math.inf)
        figures[LOG_STORED_KEY] = ingested * months * LOG_COMPRESSION_RATIO
        assumed.add((address, LOG_STORED_KEY))


def _backups(targets: UsageTargets, usage: UsageMap, assumed: set[tuple[str, str]]) -> None:
    pools: dict[str, tuple[float, dict[str, float]]] = {}
    for address, resource, region in targets.databases:
        figures = usage.get(address, {})
        storage = _provisioned(resource, figures)
        if storage is None or BACKUP_KEY in figures:
            # A figure given by hand is what is charged; that database stays out of the pool.
            continue
        retention = _retention(resource)
        need = 0.0
        if retention > 0:
            changed = as_number(figures.get(CHANGED_KEY)) or 0.0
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
        return as_number(figures.get(STORED_KEY))
    # A disk that grows by itself counts with the size it has by then.
    gib = grown_size(resource, as_number(figures.get(STORED_KEY)) or 0.0)
    if gib is None:
        gib = as_number(attribute(resource, "allocated_storage"))
    return gib * _GIB if gib is not None else None


def _retention(resource: Resource) -> float:
    days = as_number(attribute(resource, "backup_retention_period"))
    if days is not None:
        return days
    if resource.type == _DB_INSTANCE and attribute(resource, "replicate_source_db") is not None:
        return 0.0
    return float(DEFAULT_BACKUP_RETENTION_DAYS)


def _serverless(graph: EstimateGraph, usage: UsageMap, assumed: set[tuple[str, str]]) -> None:
    for address, figures in usage.items():
        duration = as_number(figures.pop(DURATION_KEY, None))
        serving = as_number(figures.pop(SERVING_KEY, None))
        resource = graph.resources.get(address)
        calls = next((as_number(figures.get(k)) for k in _INVOCATION_KEYS if k in figures), None)
        if calls and duration:
            figures.setdefault("avg_duration_ms", duration / calls)
        elif calls == 0 and resource is not None and resource.type == _FUNCTION:
            figures.setdefault("avg_duration_ms", 0.0)
            figures.setdefault(LOG_INGESTED_KEY, 0.0)
        if serving and resource is not None and "instance_seconds_per_month" not in figures:
            concurrency = as_number(_template_value(resource, "max_instance_request_concurrency"))
            at_once = max(1.0, (concurrency or _DEFAULT_CONCURRENCY) * CLOUD_RUN_PACKING)
            figures["instance_seconds_per_month"] = serving / 1000 / at_once
            assumed.add((address, "instance_seconds_per_month"))


def _capacity_units(
    targets: UsageTargets, usage: UsageMap, context: UsageContext, assumed: set[tuple[str, str]]
) -> None:
    profile = context.time_profile or (1.0,) * 24
    for address, resource, dimensions in targets.balancers:
        figures = usage.get(address)
        if figures is None:
            continue
        requests = as_number(figures.get(LB_REQUESTS_KEY))
        per_s = requests / (context.month_hours * 3600.0) if requests is not None else None
        if NEW_CONNECTIONS_KEY not in figures and per_s is not None:
            figures[NEW_CONNECTIONS_KEY] = per_s * NEW_CONNECTION_RATIO
            assumed.add((address, NEW_CONNECTIONS_KEY))
        opened = as_number(figures.get(NEW_CONNECTIONS_KEY))
        if ACTIVE_CONNECTIONS_KEY not in figures and per_s is not None and opened is not None:
            kind = str(attribute(resource, "load_balancer_type"))
            figures[ACTIVE_CONNECTIONS_KEY] = opened * CONNECTION_SECONDS[kind]
            assumed.add((address, ACTIVE_CONNECTIONS_KEY))
        if RULES_KEY not in figures:
            billed = (as_number(attribute(resource, LISTENER_RULES)) or 0.0) - FREE_LISTENER_RULES
            if billed <= 0 or per_s is not None:
                figures[RULES_KEY] = max(0.0, billed) * (per_s or 0.0)
        values = [
            (_per_hour(figures, key, context.month_hours), per_unit, key)
            for key, per_unit in dimensions
        ]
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
        figures[LCU_KEY] = round(hours * context.month_hours / len(profile), 6)
        if any((address, key) in assumed for _, _, key in values):
            assumed.add((address, LCU_KEY))


def _per_hour(figures: Mapping[str, object], key: str, month_hours: int) -> float | None:
    """Return a figure as the capacity units count it: a month's bytes as bytes per hour."""
    value = as_number(figures.get(key))
    return value / month_hours if value is not None and key == _BYTES_KEY else value


def _nat_machines(targets: UsageTargets, usage: UsageMap, assumed: set[tuple[str, str]]) -> None:
    gateways = [a for a in targets.gateways if VM_COUNT_KEY not in usage.get(a, {})]
    for address in gateways:
        count = max(1.0, targets.machines / len(gateways))
        usage.setdefault(address, {})[VM_COUNT_KEY] = count
        assumed.add((address, VM_COUNT_KEY))


def _machines(resource: Resource) -> float:
    """Return how many machines an instance or an Auto Scaling group stands for."""
    if resource.type == "aws_instance":
        return 1.0
    wanted = as_number(attribute(resource, "desired_capacity"))
    return wanted if wanted is not None else as_number(attribute(resource, "min_size")) or 0.0


def _surplus_credits(
    targets: UsageTargets, usage: UsageMap, context: UsageContext, assumed: set[tuple[str, str]]
) -> None:
    """Fill in the vCPU hours above the baseline that unlimited mode bills.

    What a quiet hour leaves of the baseline pays for a busy one of the same day: AWS charges
    only when the average of 24 hours is above it. So the average load decides, not its peak.
    Source: "Unlimited mode concepts" in the Amazon EC2 User Guide, read 2026-12-25.
    """
    for address, size, machines in targets.burstable:
        figures = usage.setdefault(address, {})
        if CREDITS_KEY in figures:
            continue
        used = as_number(figures.get(CPU_KEY))
        if used is None:
            figures[CREDITS_KEY] = 0.0
            assumed.add((address, CREDITS_KEY))
            continue
        figures[CREDITS_KEY] = _above(size, machines, used) * context.month_hours
    # No price reads the CPU time itself. Left in, it would have a server priced again at every
    # point of a sweep, though its charges stay the same.
    for address in targets.servers:
        if address in usage:
            usage[address].pop(CPU_KEY, None)


def _above(size: BurstableSize, machines: float, used_ms: float) -> float:
    """Return the vCPUs used above the baseline when a load asks ``used_ms`` of CPU a second."""
    # One credit is one vCPU for a minute, and the credits earned are the baseline.
    lasting = machines * size.earned_per_hour / 60
    return max(0.0, min(used_ms / 1000, lasting / size.baseline) - lasting)


def _node_machine(resource: Resource) -> str:
    """Return the size of the machines of an EKS node group."""
    sizes = attribute(resource, "instance_types")
    return str(sizes[0]) if isinstance(sizes, list) and sizes else ""


def node_credits(
    graph: EstimateGraph, figures: Mapping[str, Mapping[str, float]], month_hours: float
) -> dict[str, float]:
    """Return the vCPU hours above the baseline of nodes, from the pods that run on them.

    Args:
        graph: The stack, with as many nodes as its pods need.
        figures: Nodes and their CPU time, by address of the node group.
        month_hours: Hours in the month.
    """
    out: dict[str, float] = {}
    for address, found in figures.items():
        resource = graph.resources[address]
        size = BURSTABLE_AWS.get(_node_machine(resource))
        used = found.get(CPU_KEY)
        if resource.type == "aws_eks_node_group" and size is not None and used is not None:
            out[address] = _above(size, found["nodes"], used) * month_hours
    return out


def _private_machines(resource: Resource) -> float:
    """Return how many virtual machines without an address of their own a resource runs."""
    if resource.type == "google_compute_instance":
        interfaces = attribute(resource, "network_interface")
        cards = interfaces if isinstance(interfaces, list) else []
        return 0.0 if any(isinstance(c, dict) and c.get("access_config") for c in cards) else 1.0
    if resource.type in _MACHINE_GROUPS:
        return as_number(attribute(resource, "target_size")) or 1.0
    if resource.type == "google_container_node_pool":
        places = attribute(resource, "node_locations")
        zones = len(places) if isinstance(places, list) and places else 1
        return (as_number(attribute(resource, "node_count")) or 1.0) * zones
    return 0.0


def _template_value(resource: Resource, name: str) -> object:
    template = attribute(resource, "template")
    if isinstance(template, list) and template and isinstance(template[0], dict):
        return template[0].get(name)
    return None


def _viewer_shares(targets: UsageTargets, usage: UsageMap, viewers: Mapping[str, float]) -> None:
    for address, region in targets.edges:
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
