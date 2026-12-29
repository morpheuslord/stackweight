"""Utilisation of what a Kubernetes cluster grows by: its pods and its nodes.

Routing gives demand per resource, and most capacities do not depend on it. A cluster is
different: more load starts more pods, and more pods start more nodes, until a maximum. These
rows come from fitting the cluster at average and at peak load
(:func:`stackweight.kubernetes.limits.cluster_limits`), and join the others so that they are
ranked, searched for the scale that fills them and drawn in the sweep like any other limit.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from stackweight.kubernetes.fitting import FitGraph, Fitter
from stackweight.kubernetes.limits import ClusterLimit, cluster_limits
from stackweight.load.capacity import Utilisation, band_of
from stackweight.load.keys import pair_key
from stackweight.load.operations import DIMENSION_UNITS, Dimension
from stackweight.load.routing import DemandFigure, RoutingResult
from stackweight.load.trace import TraceStore
from stackweight.pricing.source import PriceSource

__all__ = ["ClusterRows"]

type _Usage = Mapping[str, Mapping[str, float]]

_WHAT = {
    Dimension.PODS: "pods the autoscaler asks for",
    Dimension.NODES: "nodes the pods need",
    Dimension.CPU_MS_PER_S: "CPU time of the pods",
}
_DRIVEN_BY = (
    Dimension.CPU_MS_PER_S,
    Dimension.API_REQUEST_PER_S,
    Dimension.QUEUE_MESSAGE_PER_S,
    Dimension.MEMORY_MB,
)


class ClusterRows:
    """The limits of one graph's clusters at any load. False when it has no cluster."""

    def __init__(self, graph: FitGraph, prices: PriceSource, excluded: frozenset[str]) -> None:
        """Read the clusters once; what does not change with the load is kept."""
        self._fitter = Fitter(graph, prices, excluded)

    def __bool__(self) -> bool:
        """Whether the graph has a cluster that runs something."""
        return bool(self._fitter.clusters)

    def _at(
        self, usage: _Usage, scale: float, steady: _Usage
    ) -> dict[tuple[str, str], ClusterLimit]:
        return {
            (r.address, r.dimension.value): r
            for r in cluster_limits(self._fitter, usage, scale, steady)
        }

    def pods(self, usage: _Usage, scale: float, steady: _Usage) -> dict[str, float]:
        """Return the pods that run at ``scale``, for each workload an autoscaler sizes.

        ``steady`` is the part of ``usage`` that is the same at any scale.
        """
        out: dict[str, float] = {}
        for number in range(len(self._fitter.clusters)):
            moment = self._fitter.moment(number, usage, scale, steady)
            out |= {a: float(p.count) for a, p in moment.pods.items() if p.high is not None}
        return out

    def added(
        self,
        rows: Sequence[Utilisation],
        routing: RoutingResult,
        usage: _Usage,
        peak: float,
        trace: TraceStore,
        steady: _Usage,
    ) -> list[Utilisation]:
        """Return ``rows`` with the clusters' own, sorted by address and dimension.

        A pair the definitions put demand on already keeps the figure routing gave it.
        """
        taken = {(u.address, u.dimension) for u in rows}
        average, high = self._at(usage, 1.0, steady), self._at(usage, peak, steady)
        out = list(rows)
        for key, row in high.items():
            if key not in taken:
                out.append(_utilisation(row, average.get(key), routing, trace))
        return sorted(out, key=lambda u: (u.address, u.dimension))

    def peaks(
        self, usage: _Usage, peak: float, taken: Collection[str], steady: _Usage
    ) -> dict[str, float]:
        """Return peak utilisation per pair key, without the pairs in ``taken``."""
        if not self._fitter.clusters:
            return {}
        found = {
            pair_key(*key): row.demand / row.capacity.value
            for key, row in self._at(usage, peak, steady).items()
        }
        return {key: value for key, value in found.items() if key not in taken}


def _by_action(row: ClusterLimit, average: float, routing: RoutingResult) -> dict[str, float]:
    """Divide a workload's figure among the actions as they divide what it is scaled by."""
    if row.cause is None:
        return {}
    for dimension in _DRIVEN_BY:
        found = routing.demand.get((row.cause, dimension.value))
        if found is not None and found.per_s_avg > 0:
            return {a: average * v / found.per_s_avg for a, v in found.by_action.items()}
    return {}


def _grown(row: ClusterLimit, usual: ClusterLimit | None) -> dict[str, Any]:
    """Return the pods or nodes at the peak, when there are more than at the average load."""
    if usual is None or row.count is None or usual.count is None or row.count <= usual.count:
        return {}
    grew = {"instances": float(row.count)}
    if row.capacity.value > usual.capacity.value:  # against what runs, not against the most
        grew["util_at_start"] = row.demand / usual.capacity.value
    return grew


def _utilisation(
    row: ClusterLimit, usual: ClusterLimit | None, routing: RoutingResult, trace: TraceStore
) -> Utilisation:
    what, unit = _WHAT[row.dimension], DIMENSION_UNITS[row.dimension]
    average = usual.demand if usual is not None else row.demand
    first = usual if usual is not None else row
    figure = row.capacity
    demand_node = trace.add(f"{what}: {row.address}", average, unit, expression="at average load")
    peak_node = trace.add(f"{what}: {row.address}", row.demand, unit, expression="at peak load")
    cap_node = trace.add(
        f"{row.dimension.value} capacity of {row.address}",
        figure.value,
        unit,
        expression=f"{figure.source.title} ({figure.scope})",
        ref=figure.entry_id,
    )
    peak = row.demand / figure.value
    node = trace.add(
        f"{row.dimension.value} utilisation of {row.address} (peak)",
        peak,
        "ratio",
        expression="peak demand / capacity",
        children=(peak_node, cap_node),
        ref=row.address,
    )
    return Utilisation(
        address=row.address,
        dimension=row.dimension.value,
        demand=DemandFigure(
            per_s_avg=average,
            per_s_peak=row.demand,
            trace_id=demand_node,
            by_action=_by_action(row, average, routing),
        ),
        capacity=figure,
        util_avg=average / first.capacity.value,
        util_peak=peak,
        band=band_of(peak),
        trace_id=node,
        **_grown(row, usual),
    )
