"""Containers whose CPU limit is enforced in slices, and waits seen from the end of a run."""

from __future__ import annotations

import statistics
from functools import cache

import pytest
from support.shape_simulator import Cpu, Program, World

from stackweight.timeline.ahead import _in_turn, _sharing
from stackweight.timeline.distribution import percentiles
from stackweight.timeline.sliced import Pauses, standstill

CONTAINERS = ((0.25, 0.006, 0.5, 0.7), (0.5, 0.025, 1.0, 0.5), (1.0, 0.026, 0.5, 0.77))
"""The limit, the CPU seconds of a request, their variation, and the share of the limit in use."""


@cache
def played(limit: float, work: float, variation: float, use: float) -> tuple[list[float], float]:
    """Return the times of requests played through a container, in order, and their delay."""
    world = World(11)
    cpu = Cpu(world, 4, limit * 0.1)
    rate, times, sizes = use * limit / work, [], []

    def request() -> Program:
        born, size = world.now, world.draw(work, variation)
        yield cpu.work(size)
        times.append(world.now - born)
        sizes.append(size)

    until = 60_000 / rate
    world.arrivals(lambda _: rate, rate, until, lambda: world.start(request()))
    world.run(until)
    return sorted(times), statistics.fmean(times) - statistics.fmean(sizes)


@pytest.mark.parametrize(("limit", "work", "variation", "use"), CONTAINERS)
def test_requests_are_held_up_as_long_as_was_played(
    limit: float, work: float, variation: float, use: float
) -> None:
    found = standstill(limit, work, variation**2, use, 0.1)
    assert found.delay == pytest.approx(played(limit, work, variation, use)[1], rel=0.12)


@pytest.mark.parametrize(("limit", "work", "variation", "use"), CONTAINERS)
def test_few_requests_carry_most_of_the_delay(
    limit: float, work: float, variation: float, use: float
) -> None:
    """The median hardly notices what makes the 95th percentile many times as long."""
    spread = variation**2
    found = standstill(limit, work, spread, use, 0.1)
    pauses = Pauses.of(found, limit, work * 1000, spread, use, found.delay * 1000)
    held = pauses.part(work * 1000, work * 1000, spread)
    times, delay = played(limit, work, variation, use)
    assert held.mean / 1000 == pytest.approx(work + delay, rel=0.1)
    median, high = percentiles(held, (0.5, 0.95))
    assert median / 1000 == pytest.approx(times[len(times) // 2], rel=0.12)
    assert high / 1000 == pytest.approx(times[int(0.95 * len(times))], rel=0.15)


def test_the_average_is_that_of_the_transform() -> None:
    found = standstill(0.5, 0.02, 1.0, 0.7, 0.1)
    held = Pauses.of(found, 0.5, 20.0, 1.0, 0.7, found.delay * 1000).part(25.0, 20.0, 1.0)
    transform = held.transform()
    assert transform is not None
    small = 1e-7
    assert (1 - transform(complex(small))).real / small == pytest.approx(held.mean, rel=0.01)


def test_long_work_stops_itself() -> None:
    """130 ms of work on half a CPU: at least 50 ms a period, so two stops or three periods."""
    found = standstill(0.5, 0.13, 0.05, 0.05, 0.1)
    held = Pauses.of(found, 0.5, 130.0, 0.0, 0.05, found.delay * 1000).part(130.0, 130.0, 0.0)
    assert 130 + 1.5 * 50 < held.mean < 130 + 2.2 * 50
    short = Pauses.of(found, 0.5, 130.0, 0.0, 0.05, found.delay * 1000).part(40.0, 40.0, 0.0)
    assert short.mean < 45


def test_a_container_that_is_hardly_used_never_stands_still() -> None:
    found = standstill(2.0, 0.005, 1.0, 0.2, 0.1)
    assert found.delay < 1e-5


def test_a_message_waits_until_as_many_have_left_as_came_before_it() -> None:
    # Ten a step arrive and five leave; after five steps twenty can leave.
    served = [5.0] * 5 + [20.0] * 5
    come = [10.0] * 10
    waiting, there = [], 0.0
    for a, b in zip(come, served, strict=True):
        there = max(0.0, there + a - b)
        waiting.append(there)
    waits, ages = _in_turn(waiting, served, 60.0)
    # In the middle of the fourth step 35 have come. 25 leave until the end of the fifth, and ten of
    # 20 in the next: at 330 s. It came at 210 s. At the pace of that moment it would be far longer.
    assert waits[3] == pytest.approx(120.0)
    assert waits[-1] == 0
    assert ages[3] == pytest.approx(120.0), "the oldest came in the second step"


def test_a_crowd_that_thins_out_lets_a_shared_request_go_earlier() -> None:
    steady = _sharing([60_000.0] * 20, 10.0)
    assert steady[0] == pytest.approx(1.0)
    thinning = _sharing([60_000.0] * 2 + [5000.0] * 18, 10.0)
    assert thinning[0] < 0.4


@pytest.mark.parametrize("work", [0.005, 0.03, 0.2])
@pytest.mark.parametrize("limit", [0.25, 0.5, 2.0])
def test_close_to_a_full_limit_requests_wait_as_at_a_slower_cpu(limit: float, work: float) -> None:
    """The line behind 99.5% of a limit is made over tens of thousands of periods.

    A container with CPU time left is ahead of the slower CPU by a period or two.
    """
    for use in (0.98, 0.99, 0.995):
        slower = work / limit / (1 - use)
        found = standstill(limit, work, 1.0, use, 0.1)
        assert slower * 0.95 - 0.2 < found.delay < slower * 1.05
