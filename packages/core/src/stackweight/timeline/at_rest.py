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
from stackweight.timeline.links import Links, LoadGraph
from stackweight.timeline.rules import scaling_of, table_scaling
from stackweight.timeline.scales import Scales, Trigger, triggers_of, unit_of
from stackweight.timeline.scaling import Scaling
from stackweight.timeline.schema import RuntimeDef

__all__ = ["scales_of"]

_BY_ITSELF: Final = (
    "aws_lambda_function",
    "google_cloud_run",
    "google_cloudfunctions",
    "azurerm_linux_function_app",
    "azurerm_windows_function_app",
    "aws_rds_cluster",
)
_TABLES: Final = {"ReadCapacityUnits": "read units", "WriteCapacityUnits": "write units"}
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
        if kind == "aws_rds_cluster_instance" and self.links.used_by(address, "aws_rds_cluster"):
            return []  # its cluster says how it grows
        if kind == "aws_dynamodb_table":
            return self._table(address)
        given = self.runtime.get(address, ())
        asked = any(entry.scaling is not None for entry in given)
        if not asked and not kind.startswith(_BY_ITSELF) and not self._has_rule(address):
            return []
        group = read_group(address, self.links, self.prices, given)
        found = self._group(address, group)
        return [found] if found is not None else []

    def _has_rule(self, address: str) -> bool:
        return scaling_of(address, self.links) is not None

    def _group(self, address: str, group: Group) -> Scales | None:
        rule, elastic, unit = group.scaling, group.elastic, unit_of(group)
        if rule is not None and (rule.moves or rule.unread) and (rule.max > 0 or rule.idle):
            fit = self.workloads.get(address)
            now = fit.pods if fit is not None else group.instances
            found = _by_rules(address, unit, rule, now, fit.runs_on if fit is not None else ())
            usd = self.monthly.get(address)
            if usd and has_count(group.type) and group.instances > 0:
                each = usd / Decimal(repr(group.instances))
                found = found.model_copy(update={"usd_per_month": Decimal(f"{each:.6g}")})
            return found
        if elastic is None or elastic.kind == "on_demand":
            return None
        follows = Trigger(kind="load", text="follows the load by itself")
        return Scales(
            address=address, unit=unit, by="the platform", low=elastic.low,
            high=_most(elastic.high), triggers=[follows], to_zero=elastic.low <= 0,
        )  # fmt: skip

    def _table(self, address: str) -> list[Scales]:
        attrs = self.links.attrs(address)
        out: list[Scales] = []
        for dimension, unit in _TABLES.items():
            rule = table_scaling(address, self.links, dimension)
            if rule is None:
                continue
            now = attrs.get("read_capacity" if "Read" in dimension else "write_capacity")
            count = float(now) if isinstance(now, int | float) else None
            out.append(_by_rules(address, unit, rule, count, metric="throughput"))
        return out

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
    found = {s.address: s for s in reader.nodes()}
    out = list(found.values())
    for address, resource in graph.resources.items():
        if address in excluded or address in found or resource.mode != "managed":
            continue
        out += reader.one(address)
    return sorted(out, key=lambda s: (s.address, s.unit))
