"""How many nodes a set of pods needs: first fit decreasing, as cluster autoscalers count.

The Kubernetes cluster autoscaler estimates new nodes with first fit decreasing bin packing
over the pods' requests
(https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md#what-are-expanders),
and Karpenter sorts pods the same way. Pods of one workload are identical, so they are placed
as groups and nodes with the same room left are kept as one entry with a count. Packing
thousands of pods then takes a few steps per workload instead of one per pod and node.

Requests decide, never limits or real use. A pod goes to an existing node with room before a
new one starts. New nodes start in the zone with the fewest, up to each pool's maximum.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Final

from stackweight.kubernetes.nodes import NodeShape

__all__ = ["MAX_NODES", "Packed", "PodGroup", "PoolRoom", "pack"]

MAX_NODES: Final = 20_000
"""Most nodes one packing starts; a larger need is reported as pods without a node."""

_EPSILON: Final = 1e-9


@dataclass(frozen=True, slots=True)
class PodGroup:
    """Identical pods to place.

    Attributes:
        key: The workload's address.
        count: How many pods.
        cpu: Cores one pod asks for.
        memory_gib: Memory one pod asks for.
        pools: Indices of the pools whose labels and taints let the pods in.
        per_node: Most of these pods on one node; ``None`` for no rule.
        spread_zones: Whether the pods must be spread evenly over the zones.
        skew: How many more of them than the emptiest zone has a zone may have then.
        one_per_zone: Whether two of them may never share a zone.
    """

    key: str
    count: int
    cpu: float
    memory_gib: float
    pools: tuple[int, ...]
    per_node: int | None = None
    spread_zones: bool = False
    one_per_zone: bool = False
    skew: int = 1


@dataclass(frozen=True, slots=True)
class PoolRoom:
    """A pool the pods can use.

    Attributes:
        shape: What one node leaves for pods.
        start: Nodes that run whatever the pods need.
        limit: Most nodes the pool can have.
        zones: How many zones its nodes are spread over.
        names: What those are called; pools share a zone when they give it the same name.
        taken_cpu: Cores the pods that run on every node ask for.
        taken_memory_gib: Memory they ask for.
        taken_pods: How many they are.
    """

    shape: NodeShape
    start: int
    limit: int
    zones: int = 1
    taken_cpu: float = 0.0
    taken_memory_gib: float = 0.0
    taken_pods: int = 0
    names: tuple[str, ...] = ()

    def room(self) -> tuple[float, float, int]:
        """Return the cores, memory and pods an empty node has left."""
        return (
            max(0.0, self.shape.cpu - self.taken_cpu),
            max(0.0, self.shape.memory_gib - self.taken_memory_gib),
            max(0, self.shape.max_pods - self.taken_pods),
        )


@dataclass(slots=True)
class Packed:
    """Where the pods went.

    Attributes:
        nodes: Nodes per pool, in the order of the pools given.
        placed: ``(workload, pool)`` to pods.
        waiting: Pods without a node per workload, with the reason.
    """

    nodes: list[int]
    placed: dict[tuple[str, int], int] = field(default_factory=dict)
    waiting: dict[str, tuple[int, str]] = field(default_factory=dict)


@dataclass(slots=True)
class _Bins:
    """Nodes of one pool and zone with the same room left."""

    pool: int
    zone: int
    nodes: int
    cpu: float
    memory: float
    pods: int


class _Packing:
    def __init__(self, pools: Sequence[PoolRoom]) -> None:
        self.pools = pools
        self.bins: list[_Bins] = []
        self.count = [0] * len(pools)
        self.by_zone = [[0] * max(1, p.zones) for p in pools]
        # A pool that doesn't name its zones shares them with the others in their order.
        named = [
            p.names if len(p.names) == max(1, p.zones) else tuple(map(str, range(max(1, p.zones))))
            for p in pools
        ]
        ids = {name: n for n, name in enumerate(dict.fromkeys(z for z_ in named for z in z_))}
        self.places = [[ids[name] for name in names] for names in named]
        for index, pool in enumerate(pools):
            zones = max(1, pool.zones)
            for zone in range(zones):
                self._start(index, zone, pool.start // zones + (zone < pool.start % zones))

    def _start(self, pool: int, zone: int, nodes: int) -> None:
        if nodes <= 0:
            return
        cpu, memory, pods = self.pools[pool].room()
        self.bins.append(_Bins(pool, self.places[pool][zone], nodes, cpu, memory, pods))
        self.count[pool] += nodes
        self.by_zone[pool][zone] += nodes

    def fill(
        self, group: PodGroup, wanted: int, zone: int | None, into: dict[int, int], first: int = 0
    ) -> int:
        """Put pods on the nodes from position ``first`` on; return how many are left."""
        kept: list[_Bins] = self.bins[:first]
        for position, bins in enumerate(self.bins[first:], start=first):
            if wanted <= 0:
                kept += self.bins[position:]
                break
            fits = 0
            if bins.pool in group.pools and (zone is None or bins.zone == zone):
                fits = _fits(group, bins.cpu, bins.memory, bins.pods)
            if fits <= 0:
                kept.append(bins)
                continue
            whole = min(bins.nodes, wanted // fits)
            rest = wanted - whole * fits if bins.nodes > whole else 0
            # Filled nodes stay ahead of the ones like them that are still untouched, so a
            # node's place in the order never changes and this is first fit to the node.
            for nodes, pods in ((whole, fits), (1 if rest else 0, rest)):
                if nodes and pods:
                    kept.append(
                        _Bins(
                            bins.pool,
                            bins.zone,
                            nodes,
                            bins.cpu - pods * group.cpu,
                            bins.memory - pods * group.memory_gib,
                            bins.pods - pods,
                        )
                    )
                    bins.nodes -= nodes
                    wanted -= nodes * pods
                    into[bins.pool] = into.get(bins.pool, 0) + nodes * pods
            if bins.nodes:
                kept.append(bins)
        self.bins = kept
        return wanted

    def grow(self, group: PodGroup, wanted: int, zone: int | None) -> bool:
        """Start the nodes the pods need in the pool that wastes least; False when none can."""
        best: tuple[float, int, int] | None = None
        for index in group.pools:
            pool = self.pools[index]
            fits = _fits(group, *pool.room())
            if fits <= 0 or self.count[index] >= min(pool.limit, MAX_NODES):
                continue
            if zone is not None and zone not in self.places[index]:
                continue
            wasted = _waste(group, pool, fits)
            if best is None or wasted < best[0]:
                best = (wasted, index, fits)
        if best is None:
            return False
        _, index, fits = best
        pool = self.pools[index]
        nodes = min(-(-wanted // fits), min(pool.limit, MAX_NODES) - self.count[index])
        if zone is not None:
            self._start(index, self.places[index].index(zone), nodes)
            return True
        zones = self.by_zone[index]
        for where, more in enumerate(_level(zones, nodes)):
            self._start(index, where, more)
        return True

    def has(self, zone: int | None) -> bool:
        """Return whether there is a node in a zone."""
        return any(
            count > 0 and place == zone
            for places, counts in zip(self.places, self.by_zone, strict=True)
            for place, count in zip(places, counts, strict=True)
        )

    def kept(self) -> tuple[list[_Bins], list[int], list[list[int]]]:
        """Return a copy of the state, to come back to with :meth:`back`."""
        return [replace(b) for b in self.bins], list(self.count), [list(z) for z in self.by_zone]

    def back(self, state: tuple[list[_Bins], list[int], list[list[int]]]) -> None:
        """Forget what was placed since."""
        self.bins, self.count, self.by_zone = state

    def close(self, cpu: float, memory: float) -> None:
        """Forget nodes too full for the smallest pod still to come."""
        self.bins = [
            b
            for b in self.bins
            if b.pods > 0 and b.cpu + _EPSILON >= cpu and b.memory + _EPSILON >= memory
        ]


def _level(zones: Sequence[int], more: int) -> list[int]:
    """Return how many of ``more`` new nodes each zone gets, keeping the zones even."""
    out = [0] * len(zones)
    total = sum(zones) + more
    share, extra = divmod(total, len(zones))
    order = sorted(range(len(zones)), key=lambda z: (-zones[z], z))
    left = more
    for rank, zone in enumerate(order):
        aim = share + (1 if rank < extra else 0)
        out[zone] = min(left, max(0, aim - zones[zone]))
        left -= out[zone]
    for zone in order:  # zones that were already above the level leave some over
        if left <= 0:
            break
        out[zone] += 1
        left -= 1
    if left > 0:
        out[order[-1]] += left
    return out


def _fits(group: PodGroup, cpu: float, memory: float, pods: int) -> int:
    fits = pods if group.per_node is None else min(pods, group.per_node)
    if group.cpu > 0:
        fits = min(fits, int((cpu + _EPSILON) / group.cpu))
    if group.memory_gib > 0:
        fits = min(fits, int((memory + _EPSILON) / group.memory_gib))
    return max(0, fits)


def _waste(group: PodGroup, pool: PoolRoom, fits: int) -> float:
    """The share of the machine left empty by a node full of these pods alone."""
    cpu = fits * group.cpu / pool.shape.machine_cpu if pool.shape.machine_cpu else 0.0
    memory = fits * group.memory_gib / pool.shape.machine_memory_gib
    return 1.0 - (cpu + memory) / 2.0


def _size(group: PodGroup, pools: Sequence[PoolRoom]) -> float:
    """How large a pod is next to the largest node it may use, by its scarcer resource."""
    own = [pools[index] for index in group.pools] or pools
    cpu = max((p.shape.cpu for p in own), default=0.0) or 1.0
    memory = max((p.shape.memory_gib for p in own), default=0.0) or 1.0
    return max(group.cpu / cpu, group.memory_gib / memory)


def _why(group: PodGroup, pools: Sequence[PoolRoom]) -> str:
    if not group.pools:
        return "no node pool has the labels and taints its pods need"
    chosen = [pools[i] for i in group.pools]
    if all(_fits(group, *p.room()) <= 0 for p in chosen):
        largest = max(chosen, key=lambda p: (p.room()[0], p.room()[1]))
        cpu, memory, _ = largest.room()
        return (
            f"one pod asks for {group.cpu:g} CPU and {group.memory_gib:.3g} GiB, and the largest "
            f"node leaves {cpu:.3g} CPU and {memory:.3g} GiB"
        )
    if group.one_per_zone:
        return "its pods may not share a zone and there are more pods than zones"
    return "the node pools are at their maximum size"


def pack(groups: Sequence[PodGroup], pools: Sequence[PoolRoom]) -> Packed:
    """Place every group and return the nodes that takes.

    Args:
        groups: The pods to place, grouped by workload. Pods that run on every node are not
            among them; they are in :attr:`PoolRoom.taken_cpu`.
        pools: The node pools.
    """
    packing = _Packing(pools)
    result = Packed(nodes=[])
    ordered = sorted(groups, key=lambda g: (-_size(g, pools), g.key))
    # The smallest pod among those still to come, to drop full nodes early.
    least: list[tuple[float, float]] = [(0.0, 0.0)] * len(ordered)
    cpu = memory = float("inf")
    for index in range(len(ordered) - 1, -1, -1):
        least[index] = (cpu, memory)
        cpu, memory = min(cpu, ordered[index].cpu), min(memory, ordered[index].memory_gib)
    for index, group in enumerate(ordered):
        waiting = _place(packing, group, result)
        if waiting:
            result.waiting[group.key] = (waiting, _why(group, pools))
        if len(packing.bins) > 64:
            packing.close(*least[index])
    result.nodes = packing.count
    return result


def _place(packing: _Packing, group: PodGroup, result: Packed) -> int:
    """Place one group; return the pods that found no node."""
    zones = sorted({z for i in group.pools for z in packing.places[i]}) or [0]
    parts: list[tuple[int, int | None]] = [(group.count, None)]
    if group.one_per_zone:
        parts = [(1, z) for z in zones[: group.count]]
    elif group.spread_zones:
        return _note(result, group, _spread(packing, group, zones))
    _, into = _fill(packing, group, parts)
    return _note(result, group, into)


def _spread(packing: _Packing, group: PodGroup, zones: Sequence[int]) -> dict[int, int]:
    """Place as many pods in every zone, and return them by pool."""
    if len(zones) < 2:
        return _fill(packing, group, [(group.count, None)])[1]
    before = packing.kept()
    share, extra = divmod(group.count, len(zones))
    parts: list[tuple[int, int | None]] = [(share + (n < extra), z) for n, z in enumerate(zones)]
    left, into = _fill(packing, group, parts)
    if not any(left):
        return into
    known = [z for z in zones if packing.has(z)]
    packing.back(before)
    if len(known) < len(zones):  # the scheduler doesn't know of a zone without a node
        return _spread(packing, group, known)
    # A zone without room for its share holds the others back, a little above its own.
    most = min(count - more for (count, _), more in zip(parts, left, strict=True)) + group.skew
    before = packing.kept()
    left, _ = _fill(packing, group, [(most, z) for z in zones])
    packing.back(before)
    parts, wanted = [], group.count
    for zone, more in zip(zones, left, strict=True):
        parts.append((min(most - more, wanted), zone))
        wanted -= parts[-1][0]
    return _fill(packing, group, parts)[1]


def _fill(
    packing: _Packing, group: PodGroup, parts: Sequence[tuple[int, int | None]]
) -> tuple[list[int], dict[int, int]]:
    """Place pods by zone; return those left over of each part, and the pods by pool."""
    into: dict[int, int] = {}
    over: list[int] = []
    for count, zone in parts:
        left = packing.fill(group, count, zone, into)
        while left > 0:
            # The nodes that ran already hold all they can take of these pods.
            running = len(packing.bins)
            if not packing.grow(group, left, zone):
                break
            left = packing.fill(group, left, zone, into, running)
        over.append(left)
    return over, into


def _note(result: Packed, group: PodGroup, into: Mapping[int, int]) -> int:
    """Keep where the pods of a group went; return how many found no node."""
    for pool, pods in into.items():
        result.placed[group.key, pool] = result.placed.get((group.key, pool), 0) + pods
    return group.count - sum(into.values())
