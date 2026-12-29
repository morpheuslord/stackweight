"""Fit a cluster's pods onto its nodes at a load, before the nodes are priced.

For every hour of the load's day profile the autoscalers decide how many pods run
(:mod:`.replicas`), and the pods are packed onto nodes by what they ask for
(:mod:`.packing`). A pool that an autoscaler sizes gets the hours' average number of nodes,
written into the resource that declares it, so the nodes are priced once and only there. A
pool with a fixed size keeps it, and pods that do not fit are reported as waiting.

Afterwards :func:`with_costs` divides each pool's cost among the workloads by what their pods
ask for. A node's price is split between its cores and its memory as Google Cloud's own price
list splits its N1 machines, which are sold by the core and by the GiB
(https://cloud.google.com/compute/vm-instance-pricing: a core costs as much as 7.46 GiB), and
whatever no pod asks for is shown as unused.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Final, Protocol, runtime_checkable

from stackweight.catalog.activation import plain_attributes
from stackweight.kubernetes.describe import WORKLOAD_TYPES
from stackweight.kubernetes.machine_groups import clusters_in
from stackweight.kubernetes.machines import Everywhere, Machine, cheapest, machines, permitted
from stackweight.kubernetes.model import ClusterFit, PoolFit, WaitingPods, WorkloadFit
from stackweight.kubernetes.nodes import (
    NodeShape,
    SystemPods,
    default_max_pods,
    node_shape,
    system_pods,
)
from stackweight.kubernetes.packing import Packed, PodGroup, PoolRoom, pack
from stackweight.kubernetes.pods import mappings
from stackweight.kubernetes.pools import (
    PICKED,
    Cluster,
    NodePool,
    with_nodes,
)
from stackweight.kubernetes.replicas import RUN_KEY, Pods, SteadyUsage, Use, job_pods, pods_at
from stackweight.kubernetes.scheduling import allowed_pools
from stackweight.kubernetes.services import SELF_MANAGED
from stackweight.kubernetes.states import AVERAGE_NODES, AVERAGE_PODS, CLUSTER
from stackweight.models.graph import Edge
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source, Unknown
from stackweight.pricing.source import PriceSource

__all__ = [
    "CLUSTER_FEES",
    "CORE_TO_GIB",
    "MANY_NODES",
    "NODE_FEES",
    "Fitted",
    "Fitter",
    "Moment",
    "Prepared",
    "node_range",
    "with_costs",
]

CORE_TO_GIB: Final = 0.031611 / 0.004237
"""GiB of memory that cost as much as one core: N1 in us-central1, USD per hour."""

MANY_NODES: Final = 10**6
"""Stands for a pool without a maximum."""
_AUTOSCALERS: Final = ("cluster-autoscaler", "karpenter/controller", "karpenter:")
_ONE_OFF: Final = ("kubernetes_job", "kubernetes_cron_job")
_JOB_NOTE: Final = "runs now and then; the nodes are not sized for it"
CLUSTER_FEES: Final = frozenset(
    {
        "cluster_hours",
        "control_plane_hours",
        "long_term_support_hours",
        "management_fee",
        "provisioned_control_plane",
        "standard_tier_hours",
    }
)
"""Cost components of a cluster that are not its nodes."""
NODE_FEES: Final = frozenset({"auto_mode_hours", "automatic_vcpu_hours", "os_disk_months"})
"""Hidden costs that are part of what a node costs."""
_ASSUMED_SCALER: Final = (
    "the pods need more nodes than the code asks for; an autoscaler between min_size and "
    "max_size is assumed, because EKS runs none by itself"
)


@runtime_checkable
class FitGraph(Protocol):
    """What fitting needs from a graph. ``StackGraph`` satisfies it."""

    @property
    def resources(self) -> Mapping[str, Resource]:
        """Resources by address."""
        ...

    @property
    def edges(self) -> Sequence[Edge]:
        """The edges between them."""
        ...

    def region_of(self, address: str) -> str | None:
        """Return the resource's known region, or ``None``."""
        ...


@dataclass(frozen=True, slots=True)
class _Workload:
    address: str
    namespace: str
    attributes: Mapping[str, Any]
    cpu: float
    memory: float
    pools: tuple[int, ...]
    per_node: int | None
    billed: str | None
    unknown: str | None


@dataclass(slots=True)
class Prepared:
    """One cluster read once: its pools, their node shapes and its workloads."""

    cluster: Cluster
    region: str | None
    pools: list[NodePool]
    shapes: list[NodeShape | None]
    problems: list[str | None]
    workloads: list[_Workload]
    everywhere: list[_Workload]
    quotas: Mapping[str, tuple[float, float, float]]
    rooms: list[PoolRoom | None] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Moment:
    """The cluster in one hour.

    Attributes:
        pods: How many pods each workload runs.
        packed: The nodes and the pods on them.
        held_back: Pods a quota keeps from starting, per workload, with the reason.
    """

    pods: dict[str, Pods]
    packed: Packed
    held_back: dict[str, tuple[int, str]]


@dataclass(slots=True)
class Fitted:
    """The graph's changed resources and what the fit found.

    Attributes:
        resources: Resources whose node or pod count follows from the pods, by address.
        clusters: The fits, without costs until :func:`with_costs`.
        hosts: Workload to the resource its traffic leaves through.
        figures: Usage figures that tell a memo the counts differ.
    """

    resources: dict[str, Resource] = field(default_factory=dict)
    clusters: list[ClusterFit] = field(default_factory=list)
    hosts: dict[str, str] = field(default_factory=dict)
    figures: dict[str, dict[str, float]] = field(default_factory=dict)


class Fitter:
    """Fits the clusters of one graph; keeps what does not change between loads.

    Args:
        graph: The stack graph, with Kubernetes objects joined to their clusters.
        prices: Where machine sizes come from.
        excluded: Addresses switched off in the scenario.
    """

    def __init__(
        self, graph: FitGraph, prices: PriceSource, excluded: frozenset[str] = frozenset()
    ) -> None:
        """Read the clusters that run something."""
        self._graph = graph
        self._prices = prices
        self._excluded = excluded
        self._machines: tuple[str, list[Machine]] | None = None
        self._packs: dict[tuple[int, tuple[int, ...]], Packed] = {}
        self._limited: dict[tuple[object, ...], Packed] = {}
        running: dict[str, list[Resource]] = {}
        for address, resource in graph.resources.items():
            home = resource.attributes.get(CLUSTER)
            if resource.type in WORKLOAD_TYPES and home is not None and address not in excluded:
                running.setdefault(str(home.value), []).append(resource)
        self.clusters = [
            self._prepare(cluster, running[cluster.address])
            for cluster in (clusters_in(graph.resources, graph.edges) if running else ())
            if cluster.address in running and cluster.address not in excluded
        ]

    # Reading

    def _prepare(self, cluster: Cluster, resources: Iterable[Resource]) -> Prepared:
        region = self._graph.region_of(cluster.address)
        listed = list(resources)
        pools = [p for p in cluster.pools if p.address not in self._excluded]
        if any(_has_autoscaler(r) for r in listed):
            pools = [
                replace(p, autoscaled=True)
                if (p.cloud == "aws" or p.self_managed) and p.high is not None
                else p
                for p in pools
            ]
        out = Prepared(
            cluster=cluster,
            region=region,
            pools=pools,
            shapes=[],
            problems=[],
            workloads=[],
            everywhere=[],
            quotas=self._quotas(),
        )
        for resource in sorted(listed, key=lambda r: r.address):
            workload = self._workload(resource, out)
            (out.everywhere if resource.type == "kubernetes_daemonset" else out.workloads).append(
                workload
            )
        for index, pool in enumerate(pools):
            if pool.rules is not None:
                pools[index] = pool = self._picked(out, index, pool)
            shape, problem = self._shape(cluster, pool, region)
            out.shapes.append(shape)
            out.problems.append(problem)
        out.rooms = [self._room(out, i) for i in range(len(pools))]
        if pools:
            what = _system(cluster).what
            also = what if cluster.auto_mode else f"each node also runs {what}"
            out.notes.append(f"{also} (assumed)")
        return out

    def _quotas(self) -> dict[str, tuple[float, float, float]]:
        """Return the cores, memory and pods each namespace may ask for in all."""
        out: dict[str, tuple[float, float, float]] = {}
        for resource in self._graph.resources.values():
            if resource.type != "kubernetes_resource_quota":
                continue
            found = plain_attributes(resource.attributes)
            space = str(found.get("namespace") or "default")
            limits = (_limit(found, "cpu"), _limit(found, "memory_gib"), _limit(found, "pods"))
            old = out.get(space, (math.inf, math.inf, math.inf))
            out[space] = (
                min(limits[0], old[0]),
                min(limits[1], old[1]),
                min(limits[2], old[2]),
            )
        return out

    def _shape(
        self, cluster: Cluster, pool: NodePool, region: str | None
    ) -> tuple[NodeShape | None, str | None]:
        if isinstance(pool.machine, Unknown):
            return None, pool.machine.reason_text()
        if region is None:
            return None, "the cluster's region is not known"
        spec = pool.size or self._prices.instance_spec(pool.cloud, pool.machine, region)
        if spec is None:
            return None, f"no published size for {pool.machine} in {region}"
        own = pool.self_managed
        usual = default_max_pods(
            pool.cloud, pool.machine, spec.vcpu, cluster.attributes, self_managed=own
        )
        most = pool.max_pods or usual
        if pool.rules is not None:
            most = min(most, usual)  # Karpenter keeps to the addresses the machine has
        shape = node_shape(pool.cloud, pool.machine, spec, most, cluster.version, self_managed=own)
        return shape, None

    def _picked(self, out: Prepared, index: int, pool: NodePool) -> NodePool:
        """Return a pool of Karpenter's with the machine it would start for its pods.

        The pods that run without load decide, so a cluster keeps one type at every load and
        costs can be compared.
        """
        if out.region is None or isinstance(pool.count, Unknown):
            return pool
        if self._machines is None or self._machines[0] != out.region:
            self._machines = (out.region, machines(self._prices, out.region))
        groups = []
        for workload in out.workloads:
            found = self._count(workload, Use()) if workload.billed is None else None
            if index not in workload.pools or workload.unknown or found is None:
                continue
            if found.count > 0:
                groups.append(self._group(workload, found.count, (0,)))
        taken = [w for w in out.everywhere if index in w.pools and w.billed is None]
        system = _system(out.cluster)
        arch = {
            str(found)
            for w in out.workloads
            if index in w.pools
            and (found := (w.attributes.get("node_selector") or {}).get("kubernetes.io/arch"))
        }
        asked = [{"key": "kubernetes.io/arch", "operator": "In", "values": sorted(arch)}]
        choices = [
            m
            for m in permitted([*(pool.rules or ()), *(asked if arch else [])], self._machines[1])
            if m.spec.vcpu <= (pool.cpu_limit or math.inf)
            and m.spec.memory_gib <= (pool.memory_limit_gib or math.inf)
        ]
        name = cheapest(
            choices,
            groups,
            Everywhere(
                cpu=system.node_cpu + sum(w.cpu for w in taken),
                memory_gib=system.node_memory_gib + sum(w.memory for w in taken),
                pods=system.node_pods + len(taken),
            ),
            zones=pool.zones,
            version=out.cluster.version,
            most_pods=pool.max_pods,
        )
        if isinstance(name, Unknown):
            return replace(pool, machine=name)
        size = next(m.spec for m in choices if m.name == name)
        limits = [
            pool.high,
            math.floor(pool.cpu_limit / size.vcpu) if pool.cpu_limit else None,
            math.floor(pool.memory_limit_gib / size.memory_gib) if pool.memory_limit_gib else None,
        ]
        known = [n for n in limits if n is not None]
        return replace(pool, machine=name, high=min(known) if known else None)

    @staticmethod
    def _group(workload: _Workload, count: int, pools: tuple[int, ...]) -> PodGroup:
        attributes = workload.attributes
        return PodGroup(
            key=workload.address,
            count=count,
            cpu=workload.cpu,
            memory_gib=workload.memory,
            pools=pools,
            per_node=workload.per_node,
            spread_zones="zone_skew" in attributes,
            one_per_zone=attributes.get("one_per_zone") is True,
            skew=skew if isinstance(skew := attributes.get("zone_skew"), int) else 1,
        )

    def _workload(self, resource: Resource, out: Prepared) -> _Workload:
        attributes = plain_attributes(resource.attributes)
        cpu, memory = attributes.get("pod_cpu_request"), attributes.get("pod_memory_request_gib")
        holes = [v.reason_text() for v in (cpu, memory) if isinstance(v, Unknown)]
        limit = 1 if attributes.get("one_per_node") is True else None
        bill = f"{resource.address}#pods"
        return _Workload(
            address=resource.address,
            namespace=str(attributes.get("namespace") or "default"),
            attributes=attributes,
            cpu=_plain(cpu),
            memory=_plain(memory),
            pools=allowed_pools(attributes, out.pools, out.region),
            per_node=limit,
            billed=bill if bill in self._graph.resources else None,
            unknown="; ".join(holes) or None,
        )

    def _room(self, out: Prepared, index: int) -> PoolRoom | None:
        """Return what a pool's nodes offer after the pods that run on every one of them."""
        shape, pool = out.shapes[index], out.pools[index]
        if shape is None:
            return None
        system = _system(out.cluster)
        cpu, memory, pods = system.node_cpu, system.node_memory_gib, system.node_pods
        for workload in out.everywhere:
            if index in workload.pools and workload.billed is None:
                cpu += workload.cpu
                memory += workload.memory
                pods += 1
        start, limit = node_range(pool)
        return PoolRoom(
            shape=shape,
            start=start,
            limit=limit,
            zones=pool.zones,
            taken_cpu=cpu,
            taken_memory_gib=memory,
            taken_pods=pods,
            names=pool.zone_names,
        )

    # Fitting

    def fit(
        self,
        usage: Mapping[str, Mapping[str, object]],
        profile: Sequence[float] | None = None,
        steady: SteadyUsage | None = None,
    ) -> Fitted:
        """Fit every cluster at the load in ``usage``.

        Args:
            usage: Usage figures per address, at average load.
            profile: Hourly multipliers of average load; a flat day when ``None``.
            steady: The part of ``usage`` that is the same at every hour.
        """
        result = Fitted()
        for number, prepared in enumerate(self.clusters):
            hours = [self.moment(number, usage, s, steady) for s in (profile or (1.0,))]
            self._record(prepared, hours, usage, result)
            self._cpu_time(prepared, hours, usage, profile or (1.0,), result, steady or {})
        return result

    def moment(
        self,
        number: int,
        usage: Mapping[str, Mapping[str, object]],
        scale: float,
        steady: SteadyUsage | None = None,
    ) -> Moment:
        """Return cluster ``number`` at ``scale`` times the load in ``usage``.

        ``steady`` is the part of ``usage`` that is the same at any scale.
        """
        return self._moment(number, self.clusters[number], usage, scale, steady or {})

    def countable(self, number: int, moment: Moment) -> bool:
        """Whether every workload of cluster ``number`` has a known size and pod count."""
        return self.why_unknown(number, moment) is None

    def why_unknown(self, number: int, moment: Moment) -> str | None:
        """Return why the pods of cluster ``number`` cannot be counted, or ``None``."""
        return self._why_unknown(self.clusters[number], (moment,))

    def is_billed_by_pod(self, number: int, address: str) -> bool:
        """Whether a workload's pods run without nodes, as on Fargate."""
        return any(
            w.billed is not None for w in self.clusters[number].workloads if w.address == address
        )

    def packed(
        self,
        number: int,
        pods: Mapping[str, int],
        limits: Sequence[int] | None,
        start: Sequence[int] | None = None,
    ) -> Packed:
        """Pack ``pods`` per workload onto at most ``limits`` nodes per pool.

        Args:
            number: The cluster, whose pools all have a known size.
            pods: How many pods each workload runs.
            limits: Most nodes by pool; no limit when ``None``.
            start: Nodes that are there whatever the pods need; ``limits`` when not given.
        """
        prepared = self.clusters[number]
        counts = tuple(
            pods.get(w.address, 0) if w.billed is None else 0 for w in prepared.workloads
        )
        most = tuple(limits) if limits is not None else (MANY_NODES,) * len(prepared.rooms)
        least = tuple(start) if start is not None else most
        key = (number, counts, most, least)
        found = self._limited.get(key)
        if found is None:
            rooms = [
                replace(r, start=min(low, high), limit=high) if r is not None else None
                for r, low, high in zip(prepared.rooms, least, most, strict=True)
            ]
            found = self._pack(replace(prepared, rooms=rooms), counts)
            self._limited[key] = found
        return found

    def filled(self, number: int, pods: Mapping[str, int], nodes: Sequence[int]) -> list[float]:
        """Return how full the nodes of each pool are: what their pods ask for, over what they have.

        CPU or memory, whichever is more, as the cluster autoscaler counts it. The scheduler
        spreads pods over the nodes, so all are taken to be as full as the average.
        """
        prepared = self.clusters[number]
        placed = self.packed(number, pods, nodes).placed
        asks = {w.address: (w.cpu, w.memory) for w in prepared.workloads}
        out: list[float] = []
        for index, (room, count) in enumerate(zip(prepared.rooms, nodes, strict=True)):
            if room is None or count <= 0:
                out.append(0.0)
                continue
            cpu, memory = room.taken_cpu * count, room.taken_memory_gib * count
            for (address, pool), number_of in placed.items():
                if pool == index and address in asks:
                    cpu += number_of * asks[address][0]
                    memory += number_of * asks[address][1]
            out.append(max(cpu / room.shape.cpu, memory / room.shape.memory_gib) / count)
        return out

    def nodes_without_limits(self, number: int, moment: Moment) -> list[int]:
        """Return the nodes per pool ``moment``'s pods need if no pool had a maximum."""
        prepared = self.clusters[number]
        counts = [
            moment.pods[w.address].count if w.billed is None and w.address in moment.pods else 0
            for w in prepared.workloads
        ]
        rooms = [replace(r, limit=MANY_NODES) if r is not None else None for r in prepared.rooms]
        return self._pack(replace(prepared, rooms=rooms), counts).nodes

    def _moment(
        self,
        number: int,
        prepared: Prepared,
        usage: Mapping[str, Mapping[str, object]],
        scale: float,
        steady: SteadyUsage,
    ) -> Moment:
        pods: dict[str, Pods] = {}
        held: dict[str, tuple[int, str]] = {}
        spent: dict[str, list[float]] = {}
        counts: list[int] = []
        for workload in prepared.workloads:
            calm = steady.get(workload.address)
            found = self._count(workload, Use.of(usage.get(workload.address, {}), scale, calm))
            count = 0 if found is None else self._allowed(prepared, workload, found, spent, held)
            if found is not None:
                pods[workload.address] = replace(found, count=count)
            counts.append(count if workload.billed is None else 0)
        key = (number, tuple(counts))
        packed = self._packs.get(key)
        if packed is None:
            packed = self._pack(prepared, counts)
            self._packs[key] = packed
        return Moment(pods, packed, held)

    def _count(self, workload: _Workload, use: Use) -> Pods | None:
        """Return the pods running now; ``None`` when that is not known."""
        type_ = self._graph.resources[workload.address].type
        if type_ in _ONE_OFF:
            return Pods(0, 0, 0)
        if type_ == "kubernetes_pod":
            return Pods(1, 1, 1)
        found = pods_at(workload.attributes, use)
        return None if isinstance(found, Unknown) else found

    @staticmethod
    def _allowed(
        prepared: Prepared,
        workload: _Workload,
        pods: Pods,
        spent: dict[str, list[float]],
        held: dict[str, tuple[int, str]],
    ) -> int:
        """Return how many of the pods the namespace's quota lets start."""
        quota = prepared.quotas.get(workload.namespace)
        if quota is None:
            return pods.count
        used = spent.setdefault(workload.namespace, [0.0, 0.0, 0.0])
        fits = pods.count
        for have, limit, each in zip(used, quota, (workload.cpu, workload.memory, 1), strict=True):
            if each > 0 and limit < math.inf:
                fits = min(fits, max(0, int((limit - have) / each + 1e-9)))
        used[0] += fits * workload.cpu
        used[1] += fits * workload.memory
        used[2] += fits
        if fits < pods.count:
            reason = f"the ResourceQuota of namespace {workload.namespace} allows no more"
            held[workload.address] = (pods.count - fits, reason)
        return fits

    def _pack(self, prepared: Prepared, counts: Sequence[int]) -> Packed:
        rooms = [r for r in prepared.rooms if r is not None]
        index = {i: n for n, i in enumerate(i for i, r in enumerate(prepared.rooms) if r)}
        groups = [
            self._group(w, count, tuple(index[p] for p in w.pools if p in index))
            for w, count in zip(prepared.workloads, counts, strict=True)
            if count > 0 and w.billed is None
        ]
        if rooms:
            groups.append(self._system(prepared, index))
        packed = pack(groups, rooms)
        if not prepared.rooms or len(rooms) == len(prepared.rooms):
            return packed
        back = {n: i for i, n in index.items()}
        nodes = [0] * len(prepared.rooms)
        for n, count in enumerate(packed.nodes):
            nodes[back[n]] = count
        placed = {(k, back[n]): v for (k, n), v in packed.placed.items()}
        return Packed(nodes, placed, packed.waiting)

    @staticmethod
    def _system(prepared: Prepared, index: Mapping[int, int]) -> PodGroup:
        """The cloud's own pods that run once per cluster: DNS and metrics."""
        system = _system(prepared.cluster)
        tolerates = {"tolerations": [{"key": "CriticalAddonsOnly", "operator": "Exists"}]}
        pools = allowed_pools(tolerates, prepared.pools, prepared.region)
        count = max(1, system.cluster_pods)
        return PodGroup(
            key="",
            count=count,
            cpu=system.cluster_cpu / count,
            memory_gib=system.cluster_memory_gib / count,
            pools=tuple(index[p] for p in pools if p in index),
        )

    # Recording

    def _record(
        self,
        prepared: Prepared,
        hours: Sequence[Moment],
        usage: Mapping[str, Mapping[str, object]],
        result: Fitted,
    ) -> None:
        unknown = self._why_unknown(prepared, hours)
        pools: list[PoolFit] = []
        for index, pool in enumerate(prepared.pools):
            fit, changed = self._pool(prepared, index, hours, unknown)
            pools.append(fit)
            if changed is not None:
                old = result.resources.get(pool.address, self._graph.resources[pool.address])
                result.resources[pool.address] = changed(old)
                result.figures.setdefault(pool.address, {})["nodes"] = fit.nodes or -1.0
        workloads = [
            self._share(prepared, w, hours, usage.get(w.address, {}), result)
            for w in sorted([*prepared.workloads, *prepared.everywhere], key=lambda w: w.address)
        ]
        busiest = max(
            hours, key=lambda h: sum(h.packed.nodes) + sum(p.count for p in h.pods.values())
        )
        waiting = {**busiest.packed.waiting} if prepared.pools else {}
        waiting.pop("", None)
        gone = [WaitingPods(address=a, pods=n, reason=r) for a, (n, r) in waiting.items()]
        gone += [
            WaitingPods(address=a, pods=n, reason=r) for a, (n, r) in busiest.held_back.items()
        ]
        result.clusters.append(
            ClusterFit(
                address=prepared.cluster.address,
                service=prepared.cluster.service,
                cloud=prepared.cluster.cloud,
                pools=pools,
                workloads=workloads,
                waiting=sorted(gone, key=lambda w: (w.address, w.reason)),
                notes=list(prepared.notes),
            )
        )

    def _cpu_time(
        self,
        prepared: Prepared,
        hours: Sequence[Moment],
        usage: Mapping[str, Mapping[str, object]],
        profile: Sequence[float],
        result: Fitted,
        steady: SteadyUsage,
    ) -> None:
        """Say how much CPU time a second the pods take of each pool with burst credits."""
        for index, pool in enumerate(prepared.pools):
            machine = pool.machine
            if not isinstance(machine, str) or not machine.startswith("t"):
                continue
            taken = nodes = 0.0
            for hour, scale in zip(hours, profile, strict=True):
                nodes += hour.packed.nodes[index]
                for (address, at), pods in hour.packed.placed.items():
                    if at == index and pods and address in hour.pods:
                        cores = Use.of(usage.get(address, {}), scale, steady.get(address)).cpu
                        taken += cores * pods / max(hour.pods[address].count, 1)
            figures = result.figures.setdefault(pool.address, {})
            figures.setdefault("nodes", nodes / len(hours))
            figures["cpu_ms_per_s"] = 1000 * taken / len(hours)

    @staticmethod
    def _why_unknown(prepared: Prepared, hours: Sequence[Moment]) -> str | None:
        """Return why the pods cannot be counted, when some workload's size is not known."""
        for workload in prepared.workloads:
            if workload.billed is not None:
                continue
            if workload.unknown is not None:
                return f"what {workload.address} asks for is not known: {workload.unknown}"
            if workload.address not in hours[0].pods:
                return f"how many pods {workload.address} runs is not known"
        return None

    def _pool(
        self, prepared: Prepared, index: int, hours: Sequence[Moment], unknown: str | None
    ) -> tuple[PoolFit, Callable[[Resource], Resource] | None]:
        pool, shape = prepared.pools[index], prepared.shapes[index]
        machine = None if isinstance(pool.machine, Unknown) else pool.machine
        base = PoolFit(address=pool.address, machine=machine, limit=pool.high)
        problem = prepared.problems[index]
        declared = pool.count if isinstance(pool.count, float) else None
        if shape is None:
            return base.model_copy(update={"nodes": declared, "reason": problem}), None
        counts = [h.packed.nodes[index] for h in hours]
        average = sum(counts) / len(counts)
        sized = pool.autoscaled or (declared is not None and max(counts) > declared)
        size = {
            "node_cpu": shape.cpu,
            "node_memory_gib": shape.memory_gib,
            "node_pods": shape.max_pods,
            "sized_by_pods": sized,
        }
        if not sized and declared is None:
            why = pool.count.reason_text() if isinstance(pool.count, Unknown) else "no node count"
            return base.model_copy(update={**size, "reason": why}), None
        if sized and unknown is not None:
            return base.model_copy(update={**size, "reason": unknown}), _unknown_nodes(
                pool, unknown
            )
        nodes = average if sized else float(declared or 0.0)
        if pool.steady:
            nodes = float(max(counts))
        simulated = _simulated(self._graph.resources[pool.address], AVERAGE_NODES)
        if simulated is not None:
            nodes, sized = simulated, True
        asked = self._asked(prepared, index, hours, counts)
        reason: str | None = None if pool.autoscaled else (_ASSUMED_SCALER if sized else None)
        if pool.steady:
            reason = "as many machines as the busiest hour needs; give nodes for the real number"
        if pool.rules is not None:
            reason = "no pod of the stack needs its nodes"
            if nodes > 0:
                reason = "; ".join(filter(None, (f"{machine} is {PICKED}", self._bought(pool))))
        fit = base.model_copy(
            update={
                **size,
                "nodes": nodes,
                "nodes_lowest": min(counts),
                "nodes_highest": max(counts),
                "cpu_share": asked[0] / (shape.cpu * nodes) if nodes and shape.cpu else None,
                "memory_share": (
                    asked[1] / (shape.memory_gib * nodes) if nodes and shape.memory_gib else None
                ),
                "reason": reason,
            }
        )
        if not sized and pool.rules is None:
            return fit, None
        given = None if pool.rules is not None else reason
        return fit, lambda resource: with_nodes(resource, pool, nodes, given)

    def _bought(self, pool: NodePool) -> str | None:
        """Say what a price stands for when a pool may run nodes on spot too."""
        way = self._graph.resources[pool.address].attributes.get("capacity_type")
        return way.reason if way is not None else None

    @staticmethod
    def _asked(
        prepared: Prepared, index: int, hours: Sequence[Moment], counts: Sequence[int]
    ) -> tuple[float, float]:
        """Return the cores and GiB pods ask for on a pool, on average over the hours."""
        room = prepared.rooms[index]
        cpu = memory = 0.0
        by_address = {w.address: w for w in prepared.workloads}
        for hour, nodes in zip(hours, counts, strict=True):
            for (address, pool), pods in hour.packed.placed.items():
                if pool == index and address in by_address:
                    cpu += pods * by_address[address].cpu
                    memory += pods * by_address[address].memory
            if room is not None:
                cpu += nodes * room.taken_cpu
                memory += nodes * room.taken_memory_gib
        return cpu / len(hours), memory / len(hours)

    def _share(
        self,
        prepared: Prepared,
        workload: _Workload,
        hours: Sequence[Moment],
        figures: Mapping[str, object],
        result: Fitted,
    ) -> WorkloadFit:
        daemon = workload in prepared.everywhere
        job = self._graph.resources[workload.address].type in _ONE_OFF
        notes: list[str] = []
        runs_on: dict[str, float] = {}
        if daemon:
            pods = 0.0
            for index in workload.pools:
                pool = prepared.pools[index]
                nodes = sum(h.packed.nodes[index] for h in hours) / len(hours)
                nodes = nodes if prepared.shapes[index] is not None else _plain(pool.count)
                pods += nodes
                if nodes > 0:
                    runs_on[pool.address] = nodes
            if (
                not workload.pools
                and prepared.cluster.pods_only
                and prepared.cluster.cloud == "aws"
            ):
                notes.append("Fargate runs no DaemonSets")
        else:
            counted = [h for h in hours if workload.address in h.pods]
            pods = float(sum(h.pods[workload.address].count for h in counted))
            if prepared.rooms and all(room is not None for room in prepared.rooms):
                pods -= sum(h.packed.waiting.get(workload.address, (0, ""))[0] for h in counted)
            pods /= len(hours)
            for hour in hours:
                for (address, index), count in hour.packed.placed.items():
                    if address == workload.address:
                        name = prepared.pools[index].address
                        runs_on[name] = runs_on.get(name, 0.0) + count / len(hours)
            notes += self._notes(workload, hours)
            if not prepared.pools and workload.billed is None:
                notes.append("the cluster has no node pool in the stack")
        simulated = _simulated(self._graph.resources[workload.address], AVERAGE_PODS)
        pods = pods if simulated is None else simulated
        if job:
            found = job_pods(workload.attributes, figures.get(RUN_KEY))
            pods = found if isinstance(found, float) else 0.0
            notes = [found if isinstance(found, str) else _JOB_NOTE]
            if isinstance(found, float) and workload.billed is None:
                runs_on = {prepared.pools[i].address: pods for i in workload.pools}
        if workload.unknown is not None:
            notes.append(workload.unknown)
        if workload.billed is not None:
            runs_on = {workload.billed: pods}
            known = not isinstance(found, str) if job else workload.address in hours[0].pods
            if not daemon and known:
                old = self._graph.resources[workload.billed]
                average = AttrValue(value=pods, source=Source.DERIVED)
                result.resources[old.address] = old.model_copy(
                    update={"attributes": {**old.attributes, "pods": average}}
                )
                result.figures.setdefault(old.address, {})["pods"] = pods
        if runs_on:
            result.hosts[workload.address] = max(sorted(runs_on), key=lambda a: runs_on[a])
        return WorkloadFit(
            address=workload.address,
            pods=pods,
            cpu=pods * workload.cpu,
            memory_gib=pods * workload.memory,
            runs_on=sorted(runs_on),
            note="; ".join(notes) or None,
        )

    @staticmethod
    def _notes(workload: _Workload, hours: Sequence[Moment]) -> list[str]:
        found = hours[0].pods.get(workload.address)
        if found is None:
            return ["how many pods it runs is not known"]
        out = [found.note] if found.note else []
        if workload.cpu <= 0 and workload.memory <= 0:
            out.append("asks for nothing, so no room is set aside for it")
        return out


def _simulated(resource: Resource, name: str) -> float | None:
    """Return the average a simulation of the load found, when there was one."""
    value = resource.attributes.get(name)
    return _plain(value.value) if value is not None else None


def _pods_and_nodes(moment: Moment) -> int:
    return sum(moment.packed.nodes) + sum(p.count for p in moment.pods.values())


def _system(cluster: Cluster) -> SystemPods:
    if cluster.service == SELF_MANAGED:
        return system_pods("self_managed")
    return system_pods("aws_auto" if cluster.auto_mode else cluster.cloud)


def _plain(value: object) -> float:
    known = isinstance(value, int | float) and not isinstance(value, bool)
    return float(value) if known else 0.0  # type: ignore[arg-type]


def _limit(attributes: Mapping[str, Any], name: str) -> float:
    value = attributes.get(name)
    return float(value) if isinstance(value, int | float) else math.inf


def _has_autoscaler(resource: Resource) -> bool:
    images = [str(c.get("image")) for c in mappings(_containers(resource))]
    return any(word in image for image in images for word in _AUTOSCALERS)


def _containers(resource: Resource) -> object:
    found = resource.attributes.get("containers")
    return found.value if found is not None else None


def node_range(pool: NodePool) -> tuple[int, int]:
    """Return the nodes a pool starts with and the most it may have."""
    count = math.ceil(pool.count) if isinstance(pool.count, float) else 0
    high = pool.high if pool.high is not None else MANY_NODES
    if pool.autoscaled:
        return pool.low or 0, max(high, pool.low or 0)
    # Only a node group of EKS is taken to have an autoscaler that the code does not show.
    managed = pool.cloud == "aws" and not pool.self_managed
    grows = managed and pool.low is not None and pool.low < high < MANY_NODES
    return count, max(count, high) if grows else count


def _unknown_nodes(pool: NodePool, reason: str) -> Callable[[Resource], Resource]:
    """Return a change that marks the pool's node count as not known."""

    def change(resource: Resource) -> Resource:
        made = with_nodes(resource, pool, 0.0)
        hole = AttrValue.unknown(reason)
        attributes = {
            name: hole if value is not resource.attributes.get(name) else value
            for name, value in made.attributes.items()
        }
        return resource.model_copy(update={"attributes": attributes})

    return change


def _pool_cost(address: str, costs: Mapping[str, Mapping[str, Decimal | None]]) -> Decimal | None:
    """Return what a pool's nodes cost, without the cluster's own fees; ``None`` if unknown."""
    parts = {c: v for c, v in costs.get(address, {}).items() if c not in CLUSTER_FEES}
    if not parts or any(v is None for v in parts.values()):
        return None
    return sum((v for v in parts.values() if v is not None), Decimal(0))


def with_costs(
    clusters: Sequence[ClusterFit],
    fitter: Fitter,
    costs: Mapping[str, Mapping[str, Decimal | None]],
) -> list[ClusterFit]:
    """Divide each pool's cost among the workloads by what their pods ask for.

    Args:
        clusters: The fits.
        fitter: The fitter that made them.
        costs: Monthly cost per address and cost component, ``None`` for an unpriced one,
            without lines for traffic.
    """
    return [
        _with_costs(fit, prepared, costs)
        for fit, prepared in zip(clusters, fitter.clusters, strict=True)
    ]


def _with_costs(
    fit: ClusterFit, prepared: Prepared, costs: Mapping[str, Mapping[str, Decimal | None]]
) -> ClusterFit:
    pools = [
        p.model_copy(update={"monthly_usd": _pool_cost(p.address, costs) if p.nodes else None})
        for p in fit.pools
    ]
    each: dict[str, tuple[Decimal, Decimal]] = {}  # cost of a core and of a GiB per pool
    for pool, shape in zip(pools, prepared.shapes, strict=True):
        if pool.monthly_usd is None or not pool.nodes or shape is None:
            continue
        weight = shape.machine_cpu * CORE_TO_GIB + shape.machine_memory_gib
        gib = pool.monthly_usd / Decimal(repr(pool.nodes * weight))
        each[pool.address] = (gib * Decimal(repr(CORE_TO_GIB)), gib)
    spent = Decimal(0)
    workloads = []
    for workload in fit.workloads:
        cost: Decimal | None = None
        billed = f"{workload.address}#pods"
        if workload.runs_on == [billed]:
            cost = _pool_cost(billed, costs)
        elif workload.runs_on and all(a in each for a in workload.runs_on):
            # Pods of one workload are alike, so its pools share them by the average price.
            rates = [each[a] for a in workload.runs_on]
            core = sum((r[0] for r in rates), Decimal(0)) / len(rates)
            memory = sum((r[1] for r in rates), Decimal(0)) / len(rates)
            cost = core * Decimal(repr(workload.cpu)) + memory * Decimal(repr(workload.memory_gib))
            spent += cost
        workloads.append(workload.model_copy(update={"monthly_usd": cost}))
    total = [p.monthly_usd for p in pools if p.monthly_usd is not None]
    empty = sum(p.nodes == 0 for p in pools)
    whole = bool(total) and len(total) + empty == len(pools)
    unused = sum(total, Decimal(0)) - spent if whole else None
    workloads.sort(key=lambda w: (-(w.monthly_usd or Decimal(0)), w.address))
    return fit.model_copy(update={"pools": pools, "workloads": workloads, "unused_usd": unused})
