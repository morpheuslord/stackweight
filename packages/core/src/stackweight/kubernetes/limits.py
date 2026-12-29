"""Where a cluster stops growing with the load, and what its pods may use until then.

Two kinds of limit:

- :class:`PodLimits` answers how much CPU time and memory a workload's pods may use together:
  the limit in the manifest times the most pods it can have. The kubelet throttles a container
  at its CPU limit and the kernel ends one that passes its memory limit
  (https://kubernetes.io/docs/concepts/configuration/manage-resources-containers/). These grow
  in step with nothing but the manifest, so they are plain capacities.
- :func:`cluster_limits` packs the pods at a load and says how close the autoscalers are to
  their maximum: pods against ``maxReplicas``, the pods' requests against the most nodes a
  pool may have, and the CPU time the load needs against the cores of the nodes that run.

A pod without a CPU limit may use whatever its node has free, so its workload gets no CPU
capacity of its own; the CPU row of the node pool shows when the nodes run out.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

from pydantic import HttpUrl

from stackweight.benchmarks.model import BenchmarkEntry, CapacityFigure, FigureSource
from stackweight.benchmarks.source import BenchmarkSource
from stackweight.catalog.activation import plain_attributes
from stackweight.kubernetes.describe import WORKLOAD_TYPES
from stackweight.kubernetes.fitting import Fitter, Moment, Prepared
from stackweight.kubernetes.replicas import CPU_KEY, SteadyUsage, scaled
from stackweight.load.operations import DIMENSION_UNITS, Dimension
from stackweight.models.resource import Resource
from stackweight.models.values import Unknown
from stackweight.pricing.source import InstanceSpec

__all__ = ["GROWS_WITH_LOAD", "ClusterLimit", "PodLimits", "cluster_limits"]

_DOCS: Final = "https://kubernetes.io/docs/"
_READ: Final = date(2026, 12, 25)
_LIMITS: Final = FigureSource(
    title="Resource limits in the manifest",
    url=HttpUrl(f"{_DOCS}concepts/configuration/manage-resources-containers/"),
    retrieved=_READ,
)
_AUTOSCALER: Final = FigureSource(
    title="maxReplicas in the manifest",
    url=HttpUrl(f"{_DOCS}tasks/run-application/horizontal-pod-autoscale/"),
    retrieved=_READ,
)
_QUOTA: Final = FigureSource(
    title="ResourceQuota in the manifest",
    url=HttpUrl(f"{_DOCS}concepts/policy/resource-quotas/"),
    retrieved=_READ,
)
_POOL: Final = FigureSource(
    title="Most nodes the pool may have, and what a node leaves for pods",
    url=HttpUrl(f"{_DOCS}concepts/cluster-administration/node-autoscaling/"),
    retrieved=_READ,
)
_CORES: Final = FigureSource(
    title="Cores of the nodes that run at this load",
    url=HttpUrl(f"{_DOCS}tasks/administer-cluster/reserve-compute-resources/"),
    retrieved=_READ,
)
_POOL_ENTRY: Final = "kubernetes.pool_max_nodes"
_CORES_ENTRY: Final = "kubernetes.node_cores"
GROWS_WITH_LOAD: Final = frozenset({_POOL_ENTRY, _CORES_ENTRY})
"""Figures that do not follow the load in a straight line, because pods come and go whole."""
_MB_PER_GIB: Final = 1024.0**3 / 1e6
_MANY: Final = 10**6
_POD_LIMITS: Final[Mapping[Dimension, tuple[str, str, float, str]]] = {
    Dimension.CPU_MS_PER_S: ("pod_cpu_limit", "kubernetes.pod_cpu_limit", 1000.0, "CPU"),
    Dimension.MEMORY_MB: (
        "pod_memory_limit_gib",
        "kubernetes.pod_memory_limit",
        _MB_PER_GIB,
        "memory",
    ),
}
_MEASURE: Final = (
    "how much of this one pod carries depends on the application; measure it and import the "
    "result as a benchmark"
)


def _known(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _most_pods(resource: Resource, attributes: Mapping[str, Any]) -> float | Unknown:
    """Return the most pods of ``resource`` that can share its load."""
    if resource.type == "kubernetes_pod":
        return 1.0
    if resource.type == "kubernetes_daemonset":
        return Unknown.of("it runs one pod on each node, so its share of the load is not known")
    if resource.type in ("kubernetes_job", "kubernetes_cron_job"):
        return Unknown.of("a job works through its queue at its own speed, whatever the load")
    name = "max_replicas" if "scaled_by" in attributes else "replicas"
    value = attributes.get(name, None if "scaled_by" in attributes else 1)
    if isinstance(value, Unknown):
        return value
    count = _known(value)
    if count is None:
        return Unknown.of(f"{name} is not known")
    return count if count > 0 else Unknown.of("it runs no pods")


class PodLimits:
    """A benchmark source that knows what a workload's manifest lets its pods use.

    A figure of the wrapped source wins: somebody measured that workload.
    """

    def __init__(self, benchmarks: BenchmarkSource) -> None:
        """Wrap ``benchmarks``."""
        self._benchmarks = benchmarks

    @property
    def entries(self) -> list[BenchmarkEntry]:
        """The wrapped source's entries, which class suggestions choose from."""
        found: list[BenchmarkEntry] = getattr(self._benchmarks, "entries", [])
        return found

    def lookup(
        self, resource: Resource, dimension: Dimension, spec: InstanceSpec | None
    ) -> CapacityFigure | Unknown:
        """Return the wrapped source's figure, else the manifest's limit, or the reason."""
        lookup = getattr(self._benchmarks, "lookup", None)
        found: CapacityFigure | Unknown | None = (
            lookup(resource, dimension, spec)
            if lookup is not None
            else self._benchmarks.capacity(resource, dimension, spec)
        )
        if isinstance(found, CapacityFigure):
            return found
        if resource.type in WORKLOAD_TYPES:
            return _pod_limit(resource, dimension)
        return found or Unknown.of(f"no benchmark for {resource.type} on {dimension.value}")

    def capacity(
        self, resource: Resource, dimension: Dimension, spec: InstanceSpec | None
    ) -> CapacityFigure | None:
        """Return the wrapped source's figure, else the manifest's limit, or None."""
        found = self.lookup(resource, dimension, spec)
        return found if isinstance(found, CapacityFigure) else None


def _pod_limit(resource: Resource, dimension: Dimension) -> CapacityFigure | Unknown:
    known = _POD_LIMITS.get(dimension)
    if known is None:
        return Unknown.of(_MEASURE)
    name, entry_id, factor, what = known
    attributes = plain_attributes(resource.attributes)
    limit = attributes.get(name)
    if isinstance(limit, Unknown):
        return limit
    each = _known(limit)
    if each is None or each <= 0:
        rest = "; see the CPU use of its nodes" if dimension is Dimension.CPU_MS_PER_S else ""
        return Unknown.of(f"its pods have no {what} limit{rest}")
    pods = _most_pods(resource, attributes)
    if isinstance(pods, Unknown):
        return pods
    return CapacityFigure(
        value=pods * each * factor,
        entry_id=entry_id,
        method="derived",
        source=_LIMITS,
        unit=DIMENSION_UNITS[dimension],
        scope=f"{pods:g} pods",
    )


@dataclass(frozen=True, slots=True)
class ClusterLimit:
    """How close a workload or a node pool is to the most it may have.

    Attributes:
        address: The workload or the pool.
        dimension: ``pods``, ``nodes`` or ``cpu_ms_per_s``.
        demand: What the load asks for, in the dimension's unit.
        capacity: The most there can be, or what there is now for ``cpu_ms_per_s``.
        cause: The workload whose load it follows, for a workload.
        count: The pods or the nodes that run at this load, where the figure is about them.
    """

    address: str
    dimension: Dimension
    demand: float
    capacity: CapacityFigure
    cause: str | None = None
    count: float | None = None


def _figure(
    dimension: Dimension, value: float, entry_id: str, source: FigureSource, scope: str
) -> CapacityFigure:
    return CapacityFigure(
        value=value,
        entry_id=entry_id,
        method="derived",
        source=source,
        unit=DIMENSION_UNITS[dimension],
        scope=scope,
    )


def cluster_limits(
    fitter: Fitter,
    usage: Mapping[str, Mapping[str, object]],
    scale: float = 1.0,
    steady: SteadyUsage | None = None,
) -> list[ClusterLimit]:
    """Return every limit the clusters meet at ``scale`` times the load in ``usage``.

    ``steady`` is the part of ``usage`` that is the same at any scale.
    """
    out: list[ClusterLimit] = []
    for number, prepared in enumerate(fitter.clusters):
        moment = fitter.moment(number, usage, scale, steady)
        out += _scaled(prepared, moment)
        if fitter.countable(number, moment):
            out += _pools(fitter, number, prepared, moment)
            out += _cores(prepared, moment, usage, scale, steady or {})
    return out


def _scaled(prepared: Prepared, moment: Moment) -> Iterator[ClusterLimit]:
    """Yield one row per workload that an autoscaler sizes by something the load shows."""
    for workload in prepared.workloads:
        pods = moment.pods.get(workload.address)
        if pods is None or pods.asked is None or not pods.high:
            continue
        most, entry, source = pods.high, "kubernetes.max_replicas", _AUTOSCALER
        if workload.address in moment.held_back:
            most, entry, source = pods.count, "kubernetes.resource_quota", _QUOTA
        figure = _figure(Dimension.PODS, max(most, 1), entry, source, "per workload")
        yield ClusterLimit(
            workload.address, Dimension.PODS, pods.asked, figure, workload.address, pods.count
        )


def _pools(
    fitter: Fitter, number: int, prepared: Prepared, moment: Moment
) -> Iterator[ClusterLimit]:
    """Yield how much of each pool, at its largest, the pods ask for.

    While every pod has a node this is their share of the largest pool's room, on whichever
    of CPU, memory and pod count is tightest. Once pods wait it is the nodes they would need,
    so the figure passes 100% exactly when a pod cannot start.
    """
    lifted: list[int] | None = None
    for index, (pool, room) in enumerate(zip(prepared.pools, prepared.rooms, strict=True)):
        if room is None or not 0 < room.limit < _MANY:
            continue
        cpu, memory, count = room.room()
        asked = [0.0, 0.0, 0.0]
        waits = False
        for workload in prepared.workloads:
            placed = moment.packed.placed.get((workload.address, index), 0)
            asked[0] += placed * workload.cpu
            asked[1] += placed * workload.memory
            asked[2] += placed
            waits = waits or (index in workload.pools and workload.address in moment.packed.waiting)
        shares = [a / h for a, h in zip(asked, (cpu, memory, count), strict=True) if h > 0]
        nodes = min(max(shares, default=0.0), float(room.limit))
        if waits:
            lifted = lifted or fitter.nodes_without_limits(number, moment)
            if lifted[index] > room.limit:
                nodes = float(lifted[index])
        figure = _figure(Dimension.NODES, room.limit, _POOL_ENTRY, _POOL, "per node pool")
        yield ClusterLimit(pool.address, Dimension.NODES, nodes, figure)


def _cores(
    prepared: Prepared,
    moment: Moment,
    usage: Mapping[str, Mapping[str, object]],
    scale: float,
    steady: SteadyUsage,
) -> Iterator[ClusterLimit]:
    """Yield the CPU time the load needs on each pool against the cores its nodes have now."""
    totals: dict[str, int] = {}
    for (address, _), placed in moment.packed.placed.items():
        totals[address] = totals.get(address, 0) + placed
    for index, (pool, shape) in enumerate(zip(prepared.pools, prepared.shapes, strict=True)):
        nodes = moment.packed.nodes[index] if index < len(moment.packed.nodes) else 0
        if shape is None or nodes <= 0:
            continue
        busy = 0.0
        for (address, where), placed in moment.packed.placed.items():
            figures = usage.get(address)
            if where == index and figures:
                calm = steady.get(address, {}).get(CPU_KEY, 0.0)
                cpu = scaled(_known(figures.get(CPU_KEY)) or 0.0, scale, calm)
                busy += cpu * placed / totals[address]
        if busy <= 0:
            continue
        figure = _figure(
            Dimension.CPU_MS_PER_S,
            nodes * shape.machine_cpu * 1000.0,
            _CORES_ENTRY,
            _CORES,
            f"{nodes} nodes",
        )
        yield ClusterLimit(pool.address, Dimension.CPU_MS_PER_S, busy, figure, count=nodes)
