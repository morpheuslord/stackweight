"""The nodes that a cluster's pods share, through time.

An autoscaler of pods adds pods in seconds, but a pod only starts where a node has room. The
workloads of a cluster share its nodes, so they are packed together, by the same rules that
size the cluster in an estimate (:mod:`stackweight.kubernetes.fitting`). When pods find no room,
the node autoscaler starts nodes after its next look
(https://docs.aws.amazon.com/eks/latest/best-practices/cas.html), up to the pool's maximum, and
takes a node away once it has not been needed for ten minutes
(https://learn.microsoft.com/azure/aks/cluster-autoscaler).

:func:`with_nodes` adds each node pool to the model as a pool that carries no load itself.
:class:`ClusterNodes` keeps their number during one simulation, and :class:`Share` is what the
scaler of one workload sees of it.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from stackweight.kubernetes.fitting import MANY_NODES, Fitter
from stackweight.kubernetes.quantities import seconds
from stackweight.timeline.facts import value_of
from stackweight.timeline.infra import NODE_POOL, Group
from stackweight.timeline.links import at
from stackweight.timeline.model import LoadModel, NodeModel, Pool
from stackweight.timeline.rules import Scaling
from stackweight.timeline.scaler import Change, Stand

__all__ = ["ClusterNodes", "Share", "with_nodes"]

_READY: Final = {
    "aws": "ec2.instance_ready_s",
    "azure": "azure.vm_ready_s",
    "gcp": "mig.instance_ready_s",
}
"""How long a machine takes to serve, by cloud; a node joins its cluster no sooner."""


def with_nodes(
    model: LoadModel,
    fitter: Fitter,
    usage: Mapping[str, Mapping[str, object]],
    peak: float = 1.0,
    starts: Mapping[str, float] | None = None,
) -> LoadModel:
    """Add the node pools of every cluster whose pods can be counted.

    Args:
        model: The model of the load. Pools are added at its end.
        fitter: The clusters of the graph.
        usage: Usage figures at average load, which decide the pods of the workloads that the
            simulation does not follow.
        peak: The highest load as a multiple of the average. Hardware of one's own is there all
            day, so where nobody says how many machines there are, this load decides.
        starts: Seconds a new node of a pool takes until it accepts pods, by the pool's address,
            where the definition says so.
    """
    given = starts or {}
    where = {address: p for p, pool in enumerate(model.pools) for address in pool.members}
    for number, prepared in enumerate(fitter.clusters):
        moment = fitter.moment(number, usage, 1.0)
        followed = {w.address: where[w.address] for w in prepared.workloads if w.address in where}
        if not prepared.pools or not followed:
            continue
        reason = fitter.why_unknown(number, moment)
        if reason is None and any(room is None for room in prepared.rooms):
            reason = next((p for p in prepared.problems if p), "a node pool's size is not known")
        if reason is not None:
            gap = f"its nodes are not simulated, so pods never wait for one: {reason}"
            model.gaps.append((prepared.cluster.address, "nodes", gap))
            continue
        first = len(model.pools)
        most_needed = fitter.moment(number, usage, max(1.0, peak)).packed.nodes
        for pool, room, now, most_now in zip(
            prepared.pools, prepared.rooms, moment.packed.nodes, most_needed, strict=True
        ):
            count = most_now if pool.steady else now
            limit = room.limit if room is not None else count
            ready = _READY.get(pool.cloud, "mig.instance_ready_s")
            group = Group(pool.address, NODE_POOL, pool.cloud)
            group.instances = float(count)
            group.ready_after = given.get(pool.address, value_of(ready))
            if not pool.steady and limit > (room.start if room is not None else count):
                name = "Karpenter" if pool.rules is not None else "cluster autoscaler"
                most = float(limit) if limit < MANY_NODES else float("inf")
                low = float(room.start) if room is not None else float(count)
                group.scaling = Scaling(name=name, min=low, max=most)
                if pool.address not in given:
                    group.facts.append(ready)
                    model.facts.add(ready)
                model.facts |= {"cluster_autoscaler.scan_s", "cluster_autoscaler.unneeded_s"}
            model.pools.append(Pool(pool.address, (pool.address,), group, float(count)))
        pods = {
            a: found.count
            for a, found in moment.pods.items()
            if not fitter.is_billed_by_pod(number, a)
        }
        model.nodes.append(
            NodeModel(fitter, number, first, len(prepared.pools), pods, dict(followed))
        )
    return model


def _habits(attributes: Mapping[str, Any], own: float | None) -> tuple[float, float]:
    """Return how often a cluster's autoscaler looks, and how long it keeps a node without need.

    Args:
        attributes: The cluster's settings; AKS has the autoscaler's among them.
        own: What the pool itself says about its nodes (Karpenter's ``consolidateAfter``).
    """
    profile = at(attributes, "auto_scaler_profile")
    scan = seconds(at(profile, "scan_interval"))
    keeps = own if own is not None else seconds(at(profile, "scale_down_unneeded"))
    return (
        scan if scan is not None else value_of("cluster_autoscaler.scan_s"),
        keeps if keeps is not None else value_of("cluster_autoscaler.unneeded_s"),
    )


@dataclass(slots=True)
class ClusterNodes:
    """The nodes of one cluster during a simulation.

    Attributes:
        model: The cluster.
        limits: Most nodes of each pool.
        fewest: Fewest nodes of each pool.
        ready: Nodes that take pods.
        needed: Nodes the pods would have without a maximum.
        ready_after: Seconds from launch until a node takes pods, by pool.
        habits: Seconds between two looks and until a node without need goes, by pool.
        changes: Every change of the nodes, by pool.
    """

    model: NodeModel
    limits: list[int]
    fewest: list[int]
    ready_after: list[float]
    ready: list[int]
    habits: list[tuple[float, float]]
    needed: list[int] = field(default_factory=list)
    pods: dict[str, int] = field(default_factory=dict)
    launching: list[deque[tuple[float, int]]] = field(default_factory=list)
    unneeded: list[float | None] = field(default_factory=list)
    changes: list[list[Change]] = field(default_factory=list)
    _running: dict[str, int] = field(default_factory=dict)
    _rooms: dict[str, int] = field(default_factory=dict)

    @staticmethod
    def of(cluster: NodeModel, pools: Sequence[Pool]) -> ClusterNodes:
        """Start with the nodes the cluster has at average load."""
        own = pools[cluster.first : cluster.first + cluster.count]
        rules = [p.group.scaling for p in own]
        prepared = cluster.fitter.clusters[cluster.number]
        ready = [round(p.instances) for p in own]
        return ClusterNodes(
            cluster,
            limits=[
                n if r is None else MANY_NODES if r.max == float("inf") else round(r.max)
                for r, n in zip(rules, ready, strict=True)
            ],
            fewest=[n if r is None else round(r.min) for r, n in zip(rules, ready, strict=True)],
            ready_after=[p.group.ready_after for p in own],
            ready=ready,
            habits=[_habits(prepared.cluster.attributes, p.idle_after) for p in prepared.pools],
            pods=dict(cluster.pods),
            needed=list(ready),
            launching=[deque() for _ in own],
            unneeded=[None] * len(own),
            changes=[[] for _ in own],
        )

    @property
    def paid(self) -> list[int]:
        """Nodes paid for, by pool: ready or starting."""
        return [n + sum(c for _, c in w) for n, w in zip(self.ready, self.launching, strict=True)]

    def arrive(self, now: float) -> None:
        """Put the nodes that finished starting into service."""
        for i, waiting in enumerate(self.launching):
            while waiting and waiting[0][0] <= now:
                self.ready[i] += waiting.popleft()[1]
                self._rooms.clear()

    def room(self, address: str, running: int) -> int:
        """Return how many pods of a workload have a place on the nodes that are ready.

        Pods that run stay where they are, so new ones only get what every running pod of
        the cluster leaves over.
        """
        if self._running.get(address) != running:
            self._running[address] = running
            self._rooms.clear()
        wanted = self.pods.get(address, 0)
        if wanted <= running:
            return running
        found = self._rooms.get(address)
        if found is None:
            low, high = running, wanted + 1  # ``low`` pods fit, ``high`` do not
            while high - low > 1:
                middle = wanted if high > wanted else (low + high) // 2
                low, high = (middle, high) if self._fits(address, middle) else (low, middle)
            found = self._rooms[address] = low
        return found

    def _fits(self, address: str, pods: int) -> bool:
        counts = {a: min(n, self._running.get(a, n)) for a, n in self.pods.items()}
        counts[address] = pods
        return not self.model.fitter.packed(self.model.number, counts, self.ready).waiting

    def want(self, address: str, pods: int) -> None:
        """Say how many pods a workload should run."""
        if self.pods.get(address) != pods:
            self.pods[address] = pods
            self._rooms.clear()

    def settle(self, now: float) -> None:
        """Start the nodes the pods need and take away those nobody has needed for a while."""
        fitter, number = self.model.fitter, self.model.number
        limited = fitter.packed(number, self.pods, self.limits, self.fewest).nodes
        self.needed = fitter.packed(number, self.pods, None, self.fewest).nodes
        for i, (wanted, paid) in enumerate(zip(limited, self.paid, strict=True)):
            if wanted > paid:
                due = now + self.habits[i][0] + self.ready_after[i]
                self.launching[i].append((due, wanted - paid))
                self.changes[i].append(Change(now, paid, wanted, 0.0, "room"))
                self.unneeded[i] = None
            elif wanted < self.ready[i] and not self.launching[i]:
                since = self.unneeded[i]
                if since is None:
                    self.unneeded[i] = now
                elif now - since >= self.habits[i][1]:
                    left = max(wanted, self.fewest[i])
                    self.changes[i].append(Change(now, self.ready[i], left, 0.0, "idle"))
                    self.ready[i] = left
                    self.unneeded[i] = None
                    self._rooms.clear()
            else:
                self.unneeded[i] = None

    def stand(self, i: int) -> Stand:
        """Return where the nodes of pool ``i`` are."""
        starting = sum(n for _, n in self.launching[i])
        most = self.limits[i] if self.limits[i] < MANY_NODES else math.inf
        return Stand(self.fewest[i], most, self.ready[i], starting)

    def pressure(self, i: int) -> float:
        """Return the nodes pool ``i`` needs over the most it may have."""
        return self.needed[i] / self.limits[i] if 0 < self.limits[i] < MANY_NODES else 0.0


@dataclass(slots=True)
class Share:
    """What one workload's scaler sees of the nodes: a :class:`~.scaler.Room`."""

    nodes: ClusterNodes
    members: tuple[str, ...]

    def room(self, now: float, running: float) -> float:
        """Return how many of the workload's pods have a place."""
        self.nodes.arrive(now)
        return float(sum(self.nodes.room(a, n) for a, n in self._each(running)))

    def ask(self, now: float, wanted: float) -> None:
        """Pass on how many pods the workload should run."""
        for address, pods in self._each(wanted):
            self.nodes.want(address, pods)
        self.nodes.settle(now)

    def _each(self, pods: float) -> list[tuple[str, int]]:
        """Divide pods evenly among the members."""
        each, more = divmod(round(pods), len(self.members))
        return [(address, each + (n < more)) for n, address in enumerate(self.members)]
