"""Pods on nodes: first fit decreasing, node by node, and its rules."""

from __future__ import annotations

import random
import time
from dataclasses import replace

import pytest

from stackweight.kubernetes.nodes import NodeShape
from stackweight.kubernetes.packing import PodGroup, PoolRoom, pack

SHAPE = NodeShape(cpu=3.92, memory_gib=13.3, max_pods=58, machine_cpu=4, machine_memory_gib=16)
FREE = 10**6


def group(name: str, count: int, cpu: float, memory: float, **more: object) -> PodGroup:
    return PodGroup(name, count, cpu, memory, more.pop("pools", (0,)), **more)  # type: ignore[arg-type]


def one_by_one(groups: list[PodGroup], pool: PoolRoom) -> int:
    """First fit decreasing, written the plain way: every pod against every node."""
    order = sorted(
        (g for g in groups for _ in range(g.count)),
        key=lambda g: (
            -max(g.cpu / pool.shape.cpu, g.memory_gib / pool.shape.memory_gib),
            g.key,
        ),
    )
    nodes: list[list[float]] = []
    holds: list[dict[str, int]] = []
    for pod in order:
        for node, held in zip(nodes, holds, strict=True):
            room = node[0] + 1e-9 >= pod.cpu and node[1] + 1e-9 >= pod.memory_gib and node[2] > 0
            if room and (pod.per_node is None or held.get(pod.key, 0) < pod.per_node):
                break
        else:
            node, held = list(pool.room()), {}
            nodes.append(node)
            holds.append(held)
        held[pod.key] = held.get(pod.key, 0) + 1
        node[0] -= pod.cpu
        node[1] -= pod.memory_gib
        node[2] -= 1
    return len(nodes)


@pytest.mark.parametrize("seed", range(60))
def test_groups_give_the_same_nodes_as_single_pods(seed: int) -> None:
    pick = random.Random(seed)
    pool = PoolRoom(SHAPE, 0, FREE)
    groups = [
        group(
            f"g{i}",
            pick.randint(1, 12),
            pick.choice([0.05, 0.1, 0.25, 0.5, 1, 2]),
            pick.choice([0.06, 0.125, 0.5, 1, 2, 4]),
            per_node=pick.choice([None, None, None, 1, 2]),
        )
        for i in range(pick.randint(1, 40))
    ]
    found = pack(groups, [pool])
    assert not found.waiting
    assert sum(found.placed.values()) == sum(g.count for g in groups)
    assert found.nodes == [one_by_one(groups, pool)]


@pytest.mark.no_cover
def test_thousands_of_workloads_pack_quickly() -> None:
    pick = random.Random(1)
    groups = [
        group(f"g{i}", pick.randint(1, 12), pick.choice([0.05, 0.25, 1]), pick.choice([0.1, 1, 4]))
        for i in range(2000)
    ]
    start = time.process_time()
    found = pack(groups, [PoolRoom(SHAPE, 0, FREE)])
    assert time.process_time() - start < 5
    assert not found.waiting


def test_pods_per_node_limit_counts() -> None:
    small = NodeShape(cpu=1.93, memory_gib=6.9, max_pods=10, machine_cpu=2, machine_memory_gib=8)
    pool = PoolRoom(small, 0, FREE, taken_pods=2)
    assert pack([group("tiny", 40, 0.01, 0.01)], [pool]).nodes == [5]


def test_daemon_pods_take_room_on_every_node() -> None:
    pool = PoolRoom(SHAPE, 0, FREE, taken_cpu=0.42)
    assert pack([group("a", 14, 0.5, 0.1)], [pool]).nodes == [2]
    assert pack([group("a", 15, 0.5, 0.1)], [pool]).nodes == [3]


def test_another_pool_does_not_change_which_pod_is_large() -> None:
    """The order goes by the nodes a pod may use: the ones asking for memory come first here."""
    small = NodeShape(cpu=1.9, memory_gib=3.2, max_pods=17, machine_cpu=2, machine_memory_gib=4)
    pods = [group("a", 4, 0.568, 1.19), group("b", 5, 0.25, 1.625)]
    alone = pack(pods, [PoolRoom(small, 0, FREE)]).nodes
    assert alone == [5]
    assert pack(pods, [PoolRoom(small, 0, FREE), PoolRoom(SHAPE, 0, FREE)]).nodes == [5, 0]


def test_one_per_node_starts_a_node_for_each() -> None:
    assert pack([group("db", 5, 0.1, 0.1, per_node=1)], [PoolRoom(SHAPE, 0, FREE)]).nodes == [5]


def test_one_per_node_is_kept_when_the_first_nodes_have_room() -> None:
    small = NodeShape(cpu=1.93, memory_gib=6.7, max_pods=29, machine_cpu=2, machine_memory_gib=8)
    pool = PoolRoom(small, 0, FREE, zones=3, taken_cpu=0.2)
    groups = [group("big", 2, 1, 0.5), group("db", 3, 0.25, 2, per_node=1)]
    assert pack([*groups, group("web", 2, 0.25, 0.25)], [pool]).nodes == [3]


def test_spread_over_zones_needs_a_node_in_each() -> None:
    pool = PoolRoom(SHAPE, 0, FREE, zones=3)
    assert pack([group("web", 3, 0.1, 0.1)], [pool]).nodes == [1]
    assert pack([group("web", 3, 0.1, 0.1, spread_zones=True)], [pool]).nodes == [3]


def test_two_pods_that_may_not_share_a_zone() -> None:
    pool = PoolRoom(SHAPE, 0, FREE, zones=2)
    found = pack([group("quorum", 3, 0.1, 0.1, one_per_zone=True)], [pool])
    assert found.nodes == [2]
    assert found.waiting["quorum"][0] == 1


def test_full_pool_leaves_pods_waiting() -> None:
    found = pack([group("web", 20, 1, 1)], [PoolRoom(SHAPE, 1, 4)])
    assert found.nodes == [4]
    count, why = found.waiting["web"]
    assert count == 8
    assert why


def test_pod_larger_than_a_node_says_so() -> None:
    found = pack([group("huge", 1, 32, 1)], [PoolRoom(SHAPE, 0, FREE)])
    assert found.nodes == [0]
    assert "huge" in found.waiting


def test_pods_go_only_to_pools_that_take_them() -> None:
    pools = [PoolRoom(SHAPE, 1, FREE), PoolRoom(SHAPE, 0, FREE)]
    found = pack([group("gpu", 2, 3, 1, pools=(1,)), group("web", 1, 1, 1, pools=(0,))], pools)
    assert found.nodes == [1, 2]
    assert found.placed == {("gpu", 1): 2, ("web", 0): 1}


def test_a_full_zone_holds_the_others_back() -> None:
    """Two nodes in one zone and one in the other, three pods each, one apart at most: 4 + 3."""
    shape = NodeShape(cpu=1.5, memory_gib=100, max_pods=50, machine_cpu=2, machine_memory_gib=104)
    left = PoolRoom(shape, start=2, limit=2, names=("a",))
    right = PoolRoom(shape, start=1, limit=1, names=("b",))
    group = PodGroup("web", 8, 0.5, 0.1, (0, 1), spread_zones=True)
    found = pack([group], [left, right])
    assert found.placed == {("web", 0): 4, ("web", 1): 3}
    assert found.waiting["web"][0] == 1
    apart = pack([replace(group, skew=2)], [left, right])
    assert apart.placed == {("web", 0): 5, ("web", 1): 3}
    # In the same zone they are one, and so are pools that don't say where they are.
    for names in (("a",), ()):
        same = [replace(left, names=names), replace(right, names=names)]
        assert not pack([group], same).waiting
    # A zone without a node is none to the scheduler.
    empty = replace(right, start=0, limit=0)
    assert pack([replace(group, count=6)], [left, empty]).placed == {("web", 0): 6}
