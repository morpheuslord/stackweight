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
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, NamedTuple

from stackweight.kubernetes.fitting import MANY_NODES, Fitter, Prepared
from stackweight.kubernetes.pools import NodePool
from stackweight.kubernetes.quantities import parse_quantity, seconds
from stackweight.kubernetes.replicas import SteadyUsage
from stackweight.timeline.billed import Bill
from stackweight.timeline.facts import value_of
from stackweight.timeline.infra import NODE_POOL, Group
from stackweight.timeline.links import at
from stackweight.timeline.model import LoadModel, NodeModel, Pool
from stackweight.timeline.rules import Scaling
from stackweight.timeline.stands import Change, Stand

__all__ = ["ClusterNodes", "Share", "with_nodes"]

_READY: Final = {
    "aws": "ec2.instance_ready_s",
    "azure": "azure.vm_ready_s",
    "gcp": "mig.instance_ready_s",
}
"""How long a machine takes to serve, by cloud; a node joins its cluster no sooner."""
_AUTOSCALER: Final = frozenset(
    {
        "cluster_autoscaler.scan_s",
        "cluster_autoscaler.unneeded_s",
        "cluster_autoscaler.after_add_s",
        "cluster_autoscaler.threshold",
    }
)
_KARPENTER: Final = frozenset({"karpenter.batch_s", "karpenter.check_s"})


def with_nodes(
    model: LoadModel,
    fitter: Fitter,
    usage: Mapping[str, Mapping[str, object]],
    peak: float = 1.0,
    starts: Mapping[str, float] | None = None,
    steady: SteadyUsage | None = None,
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
        steady: The part of ``usage`` that is no higher at the peak.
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
        model.gaps.extend(_unlike_here(prepared))
        first = len(model.pools)
        most_needed = fitter.moment(number, usage, max(1.0, peak), steady).packed.nodes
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
                model.facts |= _KARPENTER if pool.rules is not None else _AUTOSCALER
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


def _unlike_here(prepared: Prepared) -> Iterator[tuple[str, str, str]]:
    """Yield what of a cluster's nodes the simulation does in another way than the code says."""
    address = prepared.cluster.address
    if at(prepared.cluster.attributes, "cluster_autoscaling", "autoscaling_profile") == _SOONER:
        why = (
            "with the profile OPTIMIZE_UTILIZATION GKE takes nodes away sooner and publishes no "
            "times; here they go after those of the usual profile"
        )
        yield address, "scaling", why
    for workload in prepared.workloads:
        held = workload.attributes.get("unmoved_by")
        if held is None and workload.attributes.get("stays") is not True:
            continue
        by = f"{held} lets none of its pods be moved" if held else "its pods may not be moved"
        why = f"{by}, so a node that has one stays; here such nodes go when they aren't needed"
        yield workload.address, "scaling", why


_SOONER: Final = "OPTIMIZE_UTILIZATION"


class Habits(NamedTuple):
    """How a cluster's autoscaler treats its nodes.

    Attributes:
        scan: Seconds between two looks for pods without a node.
        keeps: Seconds a node has to be without need before it goes.
        after_add: Seconds after nodes were added in which none goes.
        threshold: Only nodes less full than this go; 0 when that doesn't matter.
        share: The share of the nodes that go at once; a negative number is a count.
        pace: Seconds until the next ones go.
        only_empty: Whether a node only goes when no pod is left on it.
    """

    scan: float
    keeps: float
    after_add: float = 0.0
    threshold: float = 0.0
    share: float = -1.0
    pace: float = 10.0
    only_empty: bool = False

    def at_once(self, nodes: int) -> int:
        """Return how many of ``nodes`` may go together."""
        return round(-self.share) if self.share <= 0 else math.ceil(self.share * nodes - 1e-9)


def _habits(attributes: Mapping[str, Any], pool: NodePool | None, flags: object = None) -> Habits:
    """Return how the nodes of a pool come and go.

    Args:
        attributes: The cluster's settings; AKS has the autoscaler's among them.
        pool: The pool, which has settings of its own under Karpenter.
        flags: The command line of a cluster autoscaler in the stack.
    """
    if pool is not None and pool.idle_after is not None:
        return Habits(
            value_of("karpenter.batch_s"),
            pool.idle_after + value_of("karpenter.check_s"),
            share=pool.at_once if pool.at_once is not None else 0.1,
            pace=value_of("karpenter.check_s"),
            only_empty=pool.only_empty,
        )
    profile = at(attributes, "auto_scaler_profile")

    def time(name: str, flag: str, usual: str) -> float:
        for given in (at(profile, name), at(flags, flag)):
            found = seconds(given)
            if found is not None:
                return found
        return value_of(usual)

    known = (at(profile, "scale_down_utilization_threshold"),
             at(flags, "scale-down-utilization-threshold"))  # fmt: skip
    given = next((n for v in known if (n := parse_quantity(v)) is not None), None)
    scan = time("scan_interval", "scan-interval", "cluster_autoscaler.scan_s")
    if at(flags, "scale-down-enabled") == "false":
        given = -1.0  # no node is as empty as that
    return Habits(
        scan,
        time("scale_down_unneeded", "scale-down-unneeded-time", "cluster_autoscaler.unneeded_s"),
        time("scale_down_delay_after_add", "scale-down-delay-after-add",
             "cluster_autoscaler.after_add_s"),
        given if given is not None else value_of("cluster_autoscaler.threshold") / 100,
        pace=scan,
    )  # fmt: skip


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
        habits: How the nodes of each pool come and go.
        added: When nodes were last added, by pool.
        gone: When nodes last went, by pool.
        first: The priority of workloads that have one. Their pods take the place of others.
        changes: Every change of the nodes, by pool.
    """

    model: NodeModel
    limits: list[int]
    fewest: list[int]
    ready_after: list[float]
    ready: list[int]
    habits: list[Habits]
    needed: list[int] = field(default_factory=list)
    pods: dict[str, int] = field(default_factory=dict)
    launching: list[deque[tuple[float, int]]] = field(default_factory=list)
    unneeded: list[float | None] = field(default_factory=list)
    added: list[float] = field(default_factory=list)
    gone: list[float] = field(default_factory=list)
    first: dict[str, float] = field(default_factory=dict)
    changes: list[list[Change]] = field(default_factory=list)
    _running: dict[str, int] = field(default_factory=dict)
    _rooms: dict[str, int] = field(default_factory=dict)
    _bills: list[Bill] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Start a bill for every pool, and a list of its changes."""
        self.changes = self.changes or [[] for _ in self.ready]
        self._bills = [Bill() for _ in self.ready]

    @staticmethod
    def of(cluster: NodeModel, pools: Sequence[Pool]) -> ClusterNodes:
        """Start with the nodes the cluster has at average load."""
        own = pools[cluster.first : cluster.first + cluster.count]
        rules = [p.group.scaling for p in own]
        prepared = cluster.fitter.clusters[cluster.number]
        ready = [round(p.instances) for p in own]
        told = (w.attributes.get("autoscaler_flags") for w in prepared.workloads)
        flags = next((f for f in told if f), None)
        return ClusterNodes(
            cluster,
            limits=[
                n if r is None else MANY_NODES if r.max == float("inf") else round(r.max)
                for r, n in zip(rules, ready, strict=True)
            ],
            fewest=[n if r is None else round(r.min) for r, n in zip(rules, ready, strict=True)],
            ready_after=[p.group.ready_after for p in own],
            ready=ready,
            habits=[_habits(prepared.cluster.attributes, p, flags) for p in prepared.pools],
            pods=dict(cluster.pods),
            needed=list(ready),
            launching=[deque() for _ in own],
            unneeded=[None] * len(own),
            added=[-math.inf] * len(own),
            gone=[-math.inf] * len(own),
            first={
                w.address: float(found)
                for w in prepared.workloads
                if isinstance(found := w.attributes.get("priority"), int | float)
            },
        )

    @property
    def paid(self) -> list[int]:
        """Nodes paid for, by pool: ready or starting."""
        return [n + sum(c for _, c in w) for n, w in zip(self.ready, self.launching, strict=True)]

    def bill(self, now: float) -> list[tuple[float, float]]:
        """Return, by pool, the most nodes paid for since the last call and their seconds."""
        self._pay(now)
        return [b.take(n) for b, n in zip(self._bills, self.paid, strict=True)]

    def _pay(self, now: float) -> None:
        for bill, count in zip(self._bills, self.paid, strict=True):
            bill.pay(now, count)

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
        own = self.first.get(address, 0.0)
        counts = {
            a: min(n, self._running.get(a, n))
            for a, n in self.pods.items()
            if self.first.get(a, 0.0) >= own
        }
        counts[address] = pods
        return not self.model.fitter.packed(self.model.number, counts, self.ready).waiting

    def want(self, address: str, pods: int) -> None:
        """Say how many pods a workload should run."""
        if self.pods.get(address) != pods:
            self.pods[address] = pods
            self._rooms.clear()

    def settle(self, now: float) -> None:
        """Start the nodes the pods need and take away those nobody has needed for a while."""
        self._pay(now)
        fitter, number = self.model.fitter, self.model.number
        limited = fitter.packed(number, self.pods, self.limits, self.fewest).nodes
        self.needed = fitter.packed(number, self.pods, None, self.fewest).nodes
        for i, (wanted, paid) in enumerate(zip(limited, self.paid, strict=True)):
            if wanted > paid:
                due = now + self.habits[i][0] + self.ready_after[i]
                self.launching[i].append((due, wanted - paid))
                self.added[i] = now
                self.changes[i].append(Change(now, paid, wanted, 0.0, "room"))
                self.unneeded[i] = None
            elif wanted < self.ready[i] and not self.launching[i]:
                since = self.unneeded[i]
                if since is None:
                    self.unneeded[i] = now
                elif (left := self._after_removal(i, wanted, since, now)) < self.ready[i]:
                    self.changes[i].append(Change(now, self.ready[i], left, 0.0, "idle"))
                    self.ready[i], self.gone[i] = left, now
                    if left <= wanted:
                        self.unneeded[i] = None
                    self._rooms.clear()
            else:
                self.unneeded[i] = None

    def _after_removal(self, i: int, wanted: int, since: float, now: float) -> int:
        """Return how many nodes of pool ``i`` are left when those that may go are gone."""
        habit, there = self.habits[i], self.ready[i]
        may = max(since + habit.keeps, self.added[i] + habit.after_add)
        if now < may or now == -math.inf:  # nothing goes before the simulation begins
            return there
        fitter, number = self.model.fitter, self.model.number
        pace = max(habit.pace, 1.0)
        late = min(now - max(may, self.gone[i] + pace), there * pace)  # may be long ago
        rounds = math.floor(late / pace) + 1
        left = max(wanted, self.fewest[i], there - rounds * habit.at_once(there))
        if habit.threshold:
            left = self._emptier(i, left, there)
        if habit.only_empty:
            placed = fitter.packed(number, self.pods, self.ready).placed
            left = max(left, min(there, sum(n for (_, p), n in placed.items() if p == i)))
        return min(left, there)

    def _emptier(self, i: int, low: int, there: int) -> int:
        """Return how many nodes are left when each goes only if they are less full than that.

        With every node that goes the others get fuller, so somewhere between ``low`` and those
        that are ``there`` it stops.
        """
        fitter, number, limit = self.model.fitter, self.model.number, self.habits[i].threshold

        def stays(count: int) -> bool:
            nodes = [*self.ready[:i], count, *self.ready[i + 1 :]]
            return fitter.filled(number, self.pods, nodes)[i] >= limit

        if low >= there or stays(there):
            return there
        # The fewest nodes, more than ``low``, that are too empty: one of them still goes.
        low, high = low + 1, there
        while low < high:
            middle = (low + high) // 2
            low, high = (middle + 1, high) if stays(middle) else (low, middle)
        return low - 1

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
