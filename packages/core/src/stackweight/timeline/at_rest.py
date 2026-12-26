"""Every part of a stack that can scale, before any load is played.

The groups are read as the simulation reads them (:func:`~stackweight.timeline.infra.read_group`),
the definition's own figures included, so a map shows the bounds that a played load will follow.
Pods and nodes are counted by the fit that sizes the cluster.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from decimal import Decimal
from typing import Final

from stackweight.estimate.model import LineItem
from stackweight.kubernetes.fitting import MANY_NODES, node_range
from stackweight.kubernetes.machine_groups import clusters_in
from stackweight.kubernetes.model import ClusterFit
from stackweight.load.targets import resolve_target
from stackweight.pricing.source import PriceSource
from stackweight.timeline.cost import has_count, per_instance
from stackweight.timeline.infra import Group, read_group
from stackweight.timeline.links import Links, LoadGraph, at, number
from stackweight.timeline.listed import listed
from stackweight.timeline.names import base_of
from stackweight.timeline.readers.azure_apps import plan_of
from stackweight.timeline.readers.azure_units import cosmos_scaling
from stackweight.timeline.rules import scaling_of, table_scaling
from stackweight.timeline.scales import PREPARED, Scales, Trigger, triggers_of, unit_of
from stackweight.timeline.scaling import Scaling
from stackweight.timeline.schema import RuntimeDef

__all__ = ["scales_of"]

_TABLES: Final = {"ReadCapacityUnits": "read units", "WriteCapacityUnits": "write units"}
"""The two figures of a table, by the name that a policy gives them."""
_TASKS: Final = Trigger(kind="room", text="tasks without a place")
_MEMBERS: Final = frozenset(
    {"aws_docdb_cluster_instance", "aws_neptune_cluster_instance", "aws_rds_cluster_instance"}
)
"""Databases of a cluster, written one by one: their number, or their size, changes together."""
_CLUSTER: Final = "aws_rds_cluster"
"""Its size limits hold for all of its databases."""
_ASSUMED: Final = (
    "its autoscaler is assumed: EKS runs none by itself, and the code shows none between min_size "
    "and max_size"
)
_ENDLESS: Final = 1e9


def _most(value: float) -> float | None:
    return value if value < _ENDLESS and math.isfinite(value) else None


def _by_rules(
    address: str,
    unit: str,
    rule: Scaling,
    now: float | None,
    runs_on: Sequence[str] = (),
    metric: str | None = None,
) -> Scales:
    low = 0.0 if rule.idle is not None else rule.min
    if now is not None:
        now = min(max(now, low), rule.max)
    return Scales(
        address=address,
        unit=unit,
        by=rule.name,
        now=now,
        low=low,
        high=_most(rule.max),
        triggers=triggers_of(rule, metric),
        warm=rule.warm_pool.size if rule.warm_pool is not None else 0.0,
        spot=rule.spot,
        to_zero=rule.idle is not None,
        runs_on=list(runs_on),
        unread=[f"{u.what}: {u.why}" for u in rule.unread],
    )


class _Reader:
    def __init__(
        self, graph: LoadGraph, prices: PriceSource, runtime: Sequence[RuntimeDef],
        clusters: Sequence[ClusterFit], items: Iterable[LineItem],
    ) -> None:  # fmt: skip
        self.graph = graph
        self.prices = prices
        self.links = Links(graph)
        self.runtime: dict[str, list[RuntimeDef]] = {}
        for entry in runtime:
            for address in resolve_target(entry.target, graph.resources):
                self.runtime.setdefault(address, []).append(entry)
        self.clusters = clusters
        self.workloads = {w.address: w for c in clusters for w in c.workloads}
        self.monthly: dict[str, Decimal] = {}
        for item in items:
            if item.monthly_usd is not None and per_instance(item):
                known = self.monthly.get(item.address, Decimal(0))
                self.monthly[item.address] = known + item.monthly_usd

    def one(self, address: str) -> list[Scales]:
        """Return how one resource scales; a table has a figure for reads and one for writes."""
        kind = self.graph.resources[address].type
        if kind.startswith("aws_dynamodb_table") or kind == "aws_keyspaces_table":
            return self._table(address, "Keyspaces" if "keyspaces" in kind else "DynamoDB")
        if kind.startswith("azurerm_cosmosdb_"):
            return self._container(address)
        given = self.runtime.get(address, ())
        asked = any(entry.scaling is not None or entry.hosts is not None for entry in given)
        if not asked and not self._may_scale(address):
            return []
        group = read_group(address, self.links, self.prices, given)
        members: list[str] = []
        if kind in _MEMBERS:
            if group.elastic is not None and kind.startswith(_CLUSTER):
                return []  # its cluster says how it grows
            base = base_of(address)
            members = sorted(a for a in self.graph.resources if base_of(a) == base)
            if members[0] != address:
                return []
            group.instances = float(len(members))
        found = self._group(base_of(address) if len(members) > 1 else address, group)
        if found is not None and len(members) > 1:
            found = found.model_copy(update={"members": members})
        return [s for s in (found, self._kept(address, group), self._machines(group)) if s]

    def _may_scale(self, address: str) -> bool:
        """Whether something in the code or its kind makes this resource change its size."""
        resource = self.graph.resources[address]
        if resource.type == _CLUSTER:
            return True
        if any(e.state == "followed" for e in listed(resource.provider, resource.type)):
            return True
        plan = plan_of(address, self.links)  # an app has the instances of the plan it runs on
        return any(scaling_of(a, self.links) is not None for a in (address, plan) if a)

    def _group(self, address: str, group: Group) -> Scales | None:
        rule, elastic, unit = group.scaling, group.elastic, unit_of(group)
        if rule is not None and (rule.moves or rule.unread) and (rule.max > 0 or rule.idle):
            fit = self.workloads.get(address)
            now = fit.pods if fit is not None else group.instances
            count = None if rule.jobs is not None else now  # as many Jobs as there are messages
            found = _by_rules(address, unit, rule, count, fit.runs_on if fit is not None else ())
            usd = self.monthly.get(address)
            if usd and has_count(group.type) and group.instances > 0:
                each = usd / Decimal(repr(group.instances))
                found = found.model_copy(update={"usd_per_month": Decimal(f"{each:.6g}")})
            return found
        if elastic is None or elastic.kind == "on_demand" or elastic.high <= elastic.low:
            return None
        follows = Trigger(kind="load", text="follows the load by itself")
        low = 0.0 if elastic.pauses_after is not None else elastic.low
        return Scales(
            address=address, unit=unit, by="the platform", low=low,
            high=_most(elastic.high), triggers=[follows], to_zero=low <= 0,
        )  # fmt: skip

    def _kept(self, address: str, group: Group) -> Scales | None:
        """Return how the environments change that a function keeps ready."""
        kept = group.elastic.kept if group.elastic is not None else None
        if kept is None or kept.scaling is None or not kept.scaling.moves:
            return None
        found = _by_rules(address, PREPARED, kept.scaling, kept.count, metric="prepared")
        usd = sum((self.monthly.get(a, Decimal(0)) for a in kept.paid_by), Decimal(0))
        if usd > 0 and kept.count > 0:
            each = usd / Decimal(repr(kept.count))
            found = found.model_copy(update={"usd_per_month": Decimal(f"{each:.6g}")})
        return found

    def _machines(self, group: Group) -> Scales | None:
        """Return how the machines under a service's containers change."""
        managed, given = group.managed, group.hosts
        if managed is not None and managed.moves:
            where, by = managed.group, "capacity provider"
            now, low, high = managed.count, managed.fewest, managed.most
        elif given is not None and isinstance(given.group, str) and (given.max or 0) > given.count:
            where, by = given.group, "room for tasks"
            now, low, high = given.count, given.count, given.max or given.count
        else:
            return None
        usd = self.monthly.get(where, Decimal(0)) / Decimal(repr(now)) if now > 0 else Decimal(0)
        return Scales(
            address=where, unit="instances", by=by, now=now, low=low, high=_most(high),
            triggers=[_TASKS], usd_per_month=Decimal(f"{usd:.6g}") if usd > 0 else None,
        )  # fmt: skip

    def _table(self, address: str, service: str) -> list[Scales]:
        attrs = self.links.attrs(address)
        own = at(attrs, "capacity_specification") if service == "Keyspaces" else attrs
        end = "_units" if service == "Keyspaces" else ""
        out: list[Scales] = []
        for dimension, unit in _TABLES.items():
            rule = table_scaling(address, self.links, dimension, service)
            if rule is None:
                continue
            count = number(at(own, f"{unit.split()[0]}_capacity{end}"))
            out.append(_by_rules(address, unit, rule, count, metric="throughput"))
        return out

    def _container(self, address: str) -> list[Scales]:
        """Return the throughput of a Cosmos DB container that follows the load."""
        settings = at(self.links.attrs(address), "autoscale_settings")
        most = number(at(settings, "max_throughput"))
        if most is None:
            return []
        return [_by_rules(address, "RU/s", cosmos_scaling(address, most), None)]

    def nodes(self) -> list[Scales]:
        """Return the node pools whose size follows from the pods."""
        fits = {p.address: p for c in self.clusters for p in c.pools}
        if not fits:
            return []
        out: list[Scales] = []
        for cluster in clusters_in(self.graph.resources, self.graph.edges):
            for pool in cluster.pools:
                fit = fits.get(pool.address)
                if fit is None or pool.steady:
                    continue
                low, most = node_range(pool)
                if most <= low and not fit.sized_by_pods:
                    continue
                endless = fit.limit is None or most >= MANY_NODES
                nothing = [] if pool.autoscaled else [_ASSUMED]
                usd = fit.monthly_usd / Decimal(repr(fit.nodes)) if (
                    fit.monthly_usd and fit.nodes
                ) else None  # fmt: skip
                out.append(
                    Scales(
                        address=pool.address, unit="nodes",
                        by="Karpenter" if pool.rules is not None else "cluster autoscaler",
                        now=fit.nodes, low=low, high=None if endless else float(most),
                        triggers=[Trigger(kind="room", text="pods without a place")],
                        spot=1.0 if pool.spot else 0.0,
                        unread=nothing,
                        usd_per_month=Decimal(f"{usd:.6g}") if usd is not None else None,
                    )
                )  # fmt: skip
        return out


def scales_of(
    graph: LoadGraph,
    prices: PriceSource,
    *,
    runtime: Sequence[RuntimeDef] = (),
    clusters: Sequence[ClusterFit] = (),
    items: Iterable[LineItem] = (),
    excluded: frozenset[str] = frozenset(),
) -> list[Scales]:
    """Return every part of a stack that can scale.

    Args:
        graph: The stack.
        prices: Where the sizes of machines come from.
        runtime: What the definition says about the parts.
        clusters: The pods and nodes of the estimate.
        items: The estimate's line items, for what one instance costs.
        excluded: Addresses switched off.
    """
    reader = _Reader(graph, prices, runtime, clusters, items)
    found = {(s.address, s.unit): s for s in reader.nodes()}
    nodes = {address for address, _ in found}
    for address, resource in graph.resources.items():
        if address in excluded or address in nodes or resource.mode != "managed":
            continue
        for scales in reader.one(address):
            # A capacity provider changes a group whose own code only has the bounds.
            if scales.triggers or (scales.address, scales.unit) not in found:
                found[scales.address, scales.unit] = scales
    return sorted(found.values(), key=lambda s: (s.address, s.unit))
