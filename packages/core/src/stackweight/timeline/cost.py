"""What a simulated stretch of time costs.

The estimate engine prices a month. For a profile it is asked again with the averages of the
simulation: instances, table throughput and database capacity at their average over the
profile, usage at the average load that was served, retries included. That keeps every price,
tier and allowance the same as in the estimate, and gives the monthly cost if the profile
repeats all month.

The same line items are then laid over the hours: what is paid per instance follows the
instances of that hour, what is paid per use follows the load of that hour, and the rest is the
same every hour. The hours add up to the month.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Final

from stackweight.catalog.activation import plain_attributes
from stackweight.estimate.automatic import RUNNING_SHARES, running_shares
from stackweight.estimate.commitments import HOUR_UNITS
from stackweight.estimate.model import LineItem, UsageMap
from stackweight.graph.build import StackGraph
from stackweight.kubernetes.fitting import CLUSTER_FEES
from stackweight.kubernetes.states import AVERAGE_NODES, AVERAGE_PODS
from stackweight.load.division import EVERY
from stackweight.load.targets import resolve_target
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Source
from stackweight.timeline.facts import value_of
from stackweight.timeline.infra import NODE_POOL
from stackweight.timeline.links import at
from stackweight.timeline.links import number as as_number
from stackweight.timeline.model import LoadModel, Pool, Station
from stackweight.timeline.result import CostSeries
from stackweight.timeline.scales import kept_key
from stackweight.timeline.simulate import Run

__all__ = [
    "HOURS_PER_MONTH",
    "Averages",
    "averages_of",
    "cost_series",
    "has_count",
    "monthly_of",
    "per_instance",
    "with_counts",
]

HOURS_PER_MONTH: Final = 730
_HOUR: Final = 3600.0
_CENT: Final = Decimal("0.0001")

_COUNTS: Final[Mapping[str, tuple[str, ...]]] = {
    "aws_autoscaling_group": ("desired_capacity",),
    "aws_ecs_service": ("desired_count",),
    "aws_eks_node_group": ("scaling_config", "desired_size"),
    "aws_lambda_provisioned_concurrency_config": ("provisioned_concurrent_executions",),
    "aws_apprunner_service": ("min_size",),
    "aws_sagemaker_endpoint_configuration": ("production_variants", "initial_instance_count"),
    "aws_spot_fleet_request": ("target_capacity",),
    "azurerm_linux_virtual_machine_scale_set": ("instances",),
    "azurerm_windows_virtual_machine_scale_set": ("instances",),
    "azurerm_orchestrated_virtual_machine_scale_set": ("instances",),
    "azurerm_service_plan": ("worker_count",),
    "azurerm_app_service_plan": ("sku", "capacity"),
    "azurerm_virtual_machine_scale_set": ("sku", "capacity"),
    "azurerm_eventhub_namespace": ("capacity",),
    "azurerm_servicebus_namespace": ("capacity",),
    "azurerm_signalr_service": ("sku", "capacity"),
    "azurerm_web_pubsub": ("capacity",),
    "azurerm_kubernetes_cluster_node_pool": ("node_count",),
    "google_compute_instance_group_manager": ("target_size",),
    "google_compute_region_instance_group_manager": ("target_size",),
    "google_container_node_pool": ("node_count",),
}
"""The attribute that says how many instances a group runs, by type."""


_BY_REQUEST: Final = frozenset({"google_cloud_run_service", "google_cloud_run_v2_service"})
"""What is billed for the time in which its instances have a request."""
_GATEWAY: Final = "azurerm_application_gateway"
_FEES: Final = frozenset({*CLUSTER_FEES, "fixed_hours"})
"""Components that cost the same however many instances run."""
_FOLLOWS_COUNT: Final = ("acu", "vcore", "100 ru/s", "capacity unit")
"""The units, by their first letters, that a service with its own scaling is billed in."""


@dataclass(slots=True)
class Averages:
    """The averages of a simulation that its cost rests on.

    Attributes:
        counts: Average instances by address, for resources whose code names their number.
        ratios: Average instances over those at the start, by address, for the others.
        tables: Average provisioned units by address and attribute.
        usage: Usage figures that follow from the simulation, by address.
        rates: Events per second by action, retries included.
        paid: Instances paid for in each hour over their average, by address.
        load: Load of each hour over its average.
        starts: The start of each hour, in seconds.
        lengths: The length of each, in seconds.
        shown: Average instances by the label shown.
        running: How the machine hours of a group fall into the quarters of the month, by address
            (see :func:`~stackweight.estimate.automatic.running_shares`).
        nodes: Average nodes by the address of their pool.
        pods: Average pods by workload.
        groups: The average count and the resources of each group, by the address it goes by.
        taken: The share of the requests that a service didn't refuse, by address and operation
            (:data:`~stackweight.load.division.EVERY` for all of them). Nobody pays for the rest.
    """

    counts: dict[str, float] = field(default_factory=dict)
    ratios: dict[str, float] = field(default_factory=dict)
    tables: dict[str, dict[str, float]] = field(default_factory=dict)
    usage: dict[str, dict[str, float]] = field(default_factory=dict)
    rates: dict[str, float] = field(default_factory=dict)
    paid: dict[str, list[float]] = field(default_factory=dict)
    load: list[float] = field(default_factory=list)
    starts: list[float] = field(default_factory=list)
    lengths: list[float] = field(default_factory=list)
    shown: dict[str, float] = field(default_factory=dict)
    running: dict[str, list[float]] = field(default_factory=dict)
    nodes: dict[str, float] = field(default_factory=dict)
    pods: dict[str, float] = field(default_factory=dict)
    groups: dict[str, tuple[float, tuple[str, ...]]] = field(default_factory=dict)
    taken: dict[tuple[str, str], float] = field(default_factory=dict)


def _mean(values: Sequence[float]) -> float:
    return math.fsum(values) / len(values) if values else 0.0


class _Reader:
    """Averages the steps of a run, the first ``steps`` or all of them."""

    def __init__(self, model: LoadModel, run: Run, graph: StackGraph, steps: int | None) -> None:
        self.model = model
        self.run = run
        self.graph = graph
        self.count = len(run.times) if steps is None else min(steps, len(run.times))
        per = max(1, round(_HOUR / run.step_s))
        self.hours = [range(i, min(i + per, self.count)) for i in range(0, self.count, per)]
        self.out = Averages()
        self.workloads = {p for n in model.nodes for p in n.workloads.values()}

    def mean(self, values: Sequence[float]) -> float:
        return _mean(values[: self.count])

    def by_hour(self, values: Sequence[float]) -> list[float]:
        """Return each hour's average over the whole average."""
        average = self.mean(values)
        if average <= 0:
            return [1.0] * len(self.hours)
        return [_mean([values[n] for n in hour]) / average for hour in self.hours]

    def read(self) -> Averages:
        out, series = self.out, self.run.series
        out.starts = [self.run.times[h.start] for h in self.hours]
        out.lengths = [len(h) * self.run.step_s for h in self.hours]
        actions = range(len(self.model.actions))
        total = [math.fsum(series.attempts[i][n] for i in actions) for n in range(self.count)]
        out.load = self.by_hour(total)
        for i, action in enumerate(self.model.actions):
            flow = series.attempts[i] if action.external else series.served[i]
            out.rates[action.name] = self.mean(flow)
        for p, pool in enumerate(self.model.pools):
            self._pool(p, pool)
            if p in series.refused:
                here = {i: 1.0 for i, a in enumerate(self.model.actions) if a.handler == p}
                self._taken(pool, EVERY, here, series.refused[p])
        for s, station in enumerate(self.model.stations):
            self._station(s, station)
            if station.kind == "rate" and station.dimension.endswith("_per_s"):
                name = station.dimension.removesuffix("_per_s")
                self._taken(self.model.pools[station.pool], name, station.work, series.lost[s])
        return out

    def _taken(
        self, pool: Pool, op: str, work: Mapping[int, float], refused: Sequence[float]
    ) -> None:
        """Keep the share of the requests of one kind that a service answers."""
        if not any(refused[: self.count]):
            return
        attempts = self.run.series.attempts
        came = [math.fsum(attempts[i][n] * w for i, w in work.items()) for n in range(self.count)]
        lost = math.fsum(c * r for c, r in zip(came, refused, strict=False))
        share = 1 - lost / (math.fsum(came) or 1.0)
        for address in pool.members:
            self.out.taken[address, op] = min(share, self.out.taken.get((address, op), 1.0))

    def _instances(
        self, kind: str, label: str, members: Sequence[str], before: float,
        paid: Sequence[float], of: str = "",
    ) -> None:  # fmt: skip
        """Read the instances of a group whose price is that of ``members``.

        Args:
            kind: The type of these.
            label: What the group is called in the result.
            members: The resources that its instances are billed under.
            before: The instances that the estimate counts.
            paid: Those paid for, a step at a time.
            of: The address the group goes by, where that is another than the first of these.
        """
        average, shape = self.mean(paid), self.by_hour(paid)
        self.out.shown[label] = average
        self.out.groups[of or members[0]] = average, tuple(members)
        self._runs(members, paid)
        for address in members:
            self.out.paid[address] = shape
            if kind in _COUNTS:
                self.out.counts[address] = average / len(members)
            elif before > 0:
                self.out.ratios[address] = average / before

    def _runs(self, members: Sequence[str], paid: Sequence[float]) -> None:
        """Keep how long each size of a Google Cloud group lasts, for its automatic discount."""
        google = [a for a in members if self.graph.resources[a].provider == "gcp"]
        if google:
            shares = running_shares(paid[: self.count])
            self.out.running.update(dict.fromkeys(google, shares))

    def _cluster(self, p: int, pool: Pool) -> None:
        """Read the nodes of a pool, or the pods of a workload that runs on a cluster."""
        paid = self.run.series.billed[p]
        average, shape = self.mean(paid), self.by_hour(paid)
        self.out.shown[pool.label] = average
        self.out.groups[pool.address] = average, pool.members
        if pool.group.type == NODE_POOL:
            self._runs(pool.members, paid)
        kept = self.out.nodes if pool.group.type == NODE_POOL else self.out.pods
        for address in pool.members:
            kept[address] = average / len(pool.members)
            self.out.paid[address] = shape
            self.out.paid[f"{address}#pods"] = shape

    def _pool(self, p: int, pool: Pool) -> None:
        if pool.group.type == NODE_POOL or p in self.workloads:
            self._cluster(p, pool)
            return
        group, paid = pool.group, self.run.series.billed[p]
        if group.scaling is not None and group.scaling.peak_hour:
            paid = self._peaks(self.run.series.paid[p])
        coded = group.instances * len(pool.members)
        if group.payer is not None:
            self._payer(group.payer, pool, coded, paid)
        elif group.type == _GATEWAY and group.units is not None:
            self._gateway(p, pool)
        elif group.elastic is None and (group.scaling is not None or pool.instances != coded):
            members = [a for a in group.paid_by if a in self.graph.resources] or pool.members
            kind = self.graph.resources[members[0]].type
            self._instances(kind, pool.label, members, coded, paid, pool.address)
        elif group.elastic is not None and group.elastic.kind == "acu":
            average, shape = self.mean(paid), self.by_hour(paid)
            self.out.shown[pool.label] = average
            self.out.groups[pool.address] = average, pool.members
            own = group.type.startswith("aws_rds_")
            key = "acu_hours_per_month" if own else "capacity_unit_hours_per_month"
            if group.provider == "azure":
                key = "vcore_hours_per_month"
            for address in pool.members:
                hours = average * HOURS_PER_MONTH / len(pool.members)
                self.out.usage[address] = {key: hours}
                self.out.paid[address] = shape
        elif group.type == "aws_apprunner_service":
            self._app_runner(p, pool)
        elif group.type in _BY_REQUEST:
            self._cloud_run(p, pool)
        self._kept(p, pool)
        hosts = self.run.series.hosts_billed.get(p)
        if hosts is not None and group.managed is not None:
            machines = group.managed.group
            kind = self.graph.resources[machines].type
            self._instances(kind, machines, [machines], group.managed.count, hosts)
            return
        if hosts is None or group.hosts is None or group.hosts.group is None:
            return
        members = resolve_target(group.hosts.group, self.graph.resources)
        if members:
            kind = self.graph.resources[members[0]].type
            self._instances(kind, members[0], members, group.hosts.count, hosts)

    def _app_runner(self, p: int, pool: Pool) -> None:
        """Read what App Runner bills: the memory of all instances, the CPUs of the active ones."""
        paid, elastic = self.run.series.paid[p], pool.group.elastic
        most = elastic.high if elastic is not None else 1.0
        # At least one works while requests come; those kept beside it only hold their memory.
        active = [
            min(max(math.ceil(use * most - 1e-9), 1.0), whole) if use > 0 else 0.0
            for use, whole in zip(self.run.series.occupied[p], paid, strict=True)
        ]
        billed = self.run.series.billed[p]
        self._instances(pool.group.type, pool.label, pool.members, 1.0, billed, pool.address)
        for address in pool.members:
            hours = self.mean(active) * HOURS_PER_MONTH / len(pool.members)
            self.out.usage[address] = {"active_instance_hours_per_month": hours}

    def _cloud_run(self, p: int, pool: Pool) -> None:
        """Read the time Cloud Run bills: while requests are served, or all of it.

        The instances kept at the least cost less while they have no request.
        """
        series, attrs = (
            self.run.series,
            plain_attributes(self.graph.resources[pool.members[0]].attributes),
        )
        always = at(attrs, "template", "containers", "resources", "cpu_idle") is False
        there = [n if m > 0 else 0.0 for n, m in zip(series.ready[p], series.paid[p], strict=True)]
        billed = there if always else series.serving[p]
        self.out.shown[pool.label] = self.mean(series.paid[p])
        for address in pool.members:
            month = HOURS_PER_MONTH * _HOUR / len(pool.members)
            self.out.usage[address] = {
                "instance_seconds_per_month": self.mean(billed) * month,
                "idle_instance_seconds_per_month": self.mean(series.idle[p]) * month,
            }

    def _kept(self, p: int, pool: Pool) -> None:
        """Read what a function keeps ready: its number, and how much work it takes on."""
        kept = pool.group.elastic.kept if pool.group.elastic is not None else None
        if kept is None:
            return
        count, beyond = self.run.series.kept[p], self.run.series.beyond_kept[p]
        flows = [self.run.series.attempts[i] for i, a in enumerate(self.model.actions)
                 if a.handler == p]  # fmt: skip
        each = [math.fsum(flow[n] for flow in flows) for n in range(self.count)]
        refused = self.run.series.refused.get(p) or [0.0] * self.count
        ran = math.fsum(f * (1 - r) for f, r in zip(each, refused, strict=False))
        ready = math.fsum(f * (1 - b) for f, b in zip(each, beyond, strict=False))
        share = min(ready / ran, 1.0) if ran > 0 else 0.0
        for address in pool.members:
            self.out.usage.setdefault(address, {})["provisioned_duration_share"] = share
        if kept.paid_by:
            kind = self.graph.resources[kept.paid_by[0]].type
            of = kept_key(pool.address)
            self._instances(kind, kept.paid_by[0], kept.paid_by, kept.count, count, of)

    def _peaks(self, paid: Sequence[float]) -> list[float]:
        """Return what is paid when an hour costs the most units that ran in it."""
        out = list(paid)
        for hour in self.hours:
            most = max(paid[hour.start : hour.stop])
            out[hour.start : hour.stop] = [most] * len(hour)
        return out

    def _gateway(self, p: int, pool: Pool) -> None:
        """Read the capacity units an Application Gateway is billed for in each hour.

        They follow its traffic and not its instances, but never fall under what the instances
        that the code asks for reserve.
        """
        series = self.run.series
        carried = [0.0] * self.count
        for s in pool.stations:
            station = self.model.stations[s]
            if station.dimension == "network_bps":
                carried = [
                    min(use, 1.0) * station.capacity * ready
                    for use, ready in zip(series.use[s], series.ready[p], strict=True)
                ][: self.count]
        for address in pool.members:
            attrs = plain_attributes(self.graph.resources[address].attributes)
            least = as_number(at(attrs, "sku", "capacity"))
            if least is None:
                least = as_number(at(attrs, "autoscale_configuration", "min_capacity")) or 0.0
            kept = least * value_of("appgateway.reserved_units")
            each = value_of("appgateway.unit_bytes") * len(pool.members)
            used = [max(_mean([carried[n] for n in hour]) / each, kept) for hour in self.hours]
            average = _mean(used)
            self.out.usage[address] = {"capacity_units": average}
            self.out.paid[address] = [u / average if average > 0 else 1.0 for u in used]
        if pool.group.scaling is not None:
            self.out.shown[pool.label] = self.mean(series.paid[p])

    def _payer(self, payer: str, pool: Pool, coded: float, paid: Sequence[float]) -> None:
        """Let the plan that apps run on cost what the app with the most instances needs."""
        group = pool.group
        if group.elastic is None and group.scaling is None and pool.instances == coded:
            return
        average = self.mean(paid)
        if average >= self.out.counts.get(payer, 0.0):
            kind = self.graph.resources[payer].type
            self._instances(kind, pool.label, (payer,), coded, paid, pool.address)

    def _station(self, s: int, station: Station) -> None:
        series, members = self.run.series, self.model.pools[station.pool].members
        surplus = series.surplus.get(s, [])[: self.count]
        if any(surplus):
            vcpu_hours = math.fsum(surplus) / 1000 / _HOUR
            monthly = vcpu_hours * HOURS_PER_MONTH * _HOUR / (self.count * self.run.step_s)
            for address in members:
                figures = self.out.usage.setdefault(address, {})
                figures["cpu_credit_vcpu_hours_per_month"] = monthly / len(members)
        units = series.capacity.get(s)
        if units is not None and station.autoscale is not None and station.autoscale.at_once:
            paid = self._peaks(units)
            payer = self.model.pools[station.pool].group.payer
            for address in (payer,) if payer is not None else members:
                figures = self.out.usage.setdefault(address, {})
                figures["provisioned_ru_per_s"] = self.mean(paid)
                self.out.paid[address] = self.by_hour(paid)
        elif units is not None and station.autoscale is not None:
            name = "read_capacity" if station.dimension == "db_read_per_s" else "write_capacity"
            if self.model.pools[station.pool].group.type == "aws_keyspaces_table":
                name = f"capacity_specification.{name}_units"
            for address in members:
                self.out.tables.setdefault(address, {})[name] = self.mean(units)
                self.out.paid.setdefault(address, self.by_hour(units))


def averages_of(
    model: LoadModel, run: Run, graph: StackGraph, steps: int | None = None
) -> Averages:
    """Return the averages of ``run`` that its cost rests on.

    Args:
        model: The model that was run.
        run: The run.
        graph: The stack, to find the machines behind containers.
        steps: Only look at this many first steps; all of them when None.
    """
    return _Reader(model, run, graph, steps).read()


def _replaced(value: JSONValue, path: Sequence[str], number: float) -> JSONValue:
    """Return a nested attribute value with one number replaced."""
    if not path:
        return number
    if isinstance(value, list):
        return [_replaced(value[0], path, number), *value[1:]] if value else value
    if isinstance(value, dict):
        return {**value, path[0]: _replaced(value.get(path[0]), path[1:], number)}
    return value


def _set(resource: Resource, path: Sequence[str], number: float) -> Resource:
    name, rest = path[0], path[1:]
    old = resource.attributes.get(name)
    number = round(number, 6)
    value = _replaced(old.value if old is not None else None, rest, number) if rest else number
    if rest and old is None:
        return resource
    attributes = {**resource.attributes, name: AttrValue(value=value, source=Source.OVERRIDE)}
    return resource.model_copy(update={"attributes": attributes})


def with_counts(graph: StackGraph, averages: Averages) -> StackGraph:
    """Return ``graph`` with every group at its average size."""
    changed: dict[str, Resource] = {}
    for address, count in averages.counts.items():
        resource = graph.resources[address]
        changed[address] = _set(resource, _COUNTS[resource.type], count)
    for address, figures in averages.tables.items():
        resource = graph.resources[address]
        for name, units in figures.items():
            resource = _set(resource, name.split("."), units)
        changed[address] = resource
    for name, given in ((AVERAGE_NODES, averages.nodes), (AVERAGE_PODS, averages.pods)):
        for address, count in given.items():
            resource = changed.get(address, graph.resources[address])
            changed[address] = _set(resource, (name,), count)
    for address, shares in averages.running.items():
        resource = changed.get(address, graph.resources[address])
        value = AttrValue(value=list(shares), source=Source.OVERRIDE)
        attributes = {**resource.attributes, RUNNING_SHARES: value}
        changed[address] = resource.model_copy(update={"attributes": attributes})
    if not changed:
        return graph
    return graph.model_copy(update={"resources": {**graph.resources, **changed}})


def merged_usage(usage: UsageMap, averages: Averages) -> UsageMap:
    """Return ``usage`` with the figures the simulation gives."""
    out = {address: dict(keys) for address, keys in usage.items()}
    for address, figures in averages.usage.items():
        for key, value in figures.items():
            out.setdefault(address, {}).setdefault(key, value)
    return out


def has_count(type_: str) -> bool:
    """Whether the estimate multiplies the price of this type by a count in its code."""
    return type_ in _COUNTS


def per_instance(item: LineItem) -> bool:
    """Whether every instance pays ``item`` again: its hours and disks, not the traffic.

    Data sent, logs and other figures of the whole load stay the same when more instances
    share it.
    """
    if item.category == "usage" or item.flow is not None:
        return False
    read = any(key.startswith("usage.") for key in item.input_sources)
    return not read or item.unit.lower() in HOUR_UNITS


def monthly_of(items: Sequence[LineItem], averages: Averages) -> dict[int, Decimal]:
    """Return each priced item's monthly cost at the average size of its group, by position."""
    out: dict[int, Decimal] = {}
    for n, item in enumerate(items):
        if item.monthly_usd is None:
            continue
        ratio = averages.ratios.get(item.address)
        scaled = ratio is not None and per_instance(item)
        out[n] = item.monthly_usd * Decimal(repr(ratio)) if scaled else item.monthly_usd
    return out


def _each(averages: Averages, by_count: Mapping[str, Decimal]) -> dict[str, Decimal]:
    """Return what one more of each group's instances adds to an hour, by its address."""
    out: dict[str, Decimal] = {}
    for address, (average, members) in averages.groups.items():
        usd = sum((by_count.get(m, Decimal(0)) for m in members), Decimal(0))
        if usd > 0 and average > 0:
            out[address] = usd / Decimal(repr(average)) / HOURS_PER_MONTH
    return {k: Decimal(f"{v:.6g}") for k, v in sorted(out.items())}


def cost_series(
    items: Sequence[LineItem],
    averages: Averages,
    *,
    steady: Decimal | None,
    repeats: bool,
) -> CostSeries:
    """Lay the monthly line items over the hours of the profile.

    Args:
        items: The line items of the estimate at the averages.
        averages: The averages.
        steady: The monthly total of the estimate without a profile.
        repeats: Whether the profile repeats.
    """
    monthly = monthly_of(items, averages)
    flat = Decimal(0)
    by_load = Decimal(0)
    by_count: dict[str, Decimal] = {}
    for n, usd in monthly.items():
        item = items[n]
        if (item.address in averages.paid and item.component_id not in _FEES) and (
            per_instance(item)
            or item.unit.lower().startswith(_FOLLOWS_COUNT)
            or item.component_id == "serverless_capacity"
        ):
            by_count[item.address] = by_count.get(item.address, Decimal(0)) + usd
        elif not per_instance(item):
            by_load += usd
        else:
            flat += usd
    hours: list[Decimal] = []
    for n, length in enumerate(averages.lengths):
        month = flat + by_load * Decimal(repr(averages.load[n]))
        for address, usd in by_count.items():
            month += usd * Decimal(repr(averages.paid[address][n]))
        share = Decimal(repr(length / _HOUR)) / HOURS_PER_MONTH
        hours.append((month * share).quantize(_CENT))
    total = sum(hours, Decimal(0))
    whole = sum(monthly.values(), Decimal(0))
    seconds = Decimal(repr(math.fsum(averages.lengths) / _HOUR))
    extra = None
    if not repeats and steady is not None:
        extra = (total - steady * seconds / HOURS_PER_MONTH).quantize(_CENT)
    note = (
        "The monthly figure is the estimate with the average instances and load of the profile. "
        "Hours share it by the instances and the load they had."
    )
    if any(item.monthly_usd is None for item in items):
        note += " Parts without a price are not in it."
    return CostSeries(
        starts_s=averages.starts,
        usd=hours,
        total_usd=total,
        usd_per_month=whole.quantize(_CENT) if repeats else None,
        steady_usd_per_month=steady,
        extra_usd=extra,
        per_instance_hour=_each(averages, by_count),
        average_instances={k: round(v, 3) for k, v in sorted(averages.shown.items())},
        note=note,
    )
