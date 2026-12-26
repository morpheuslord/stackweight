"""One event loop in a container with a CPU limit: full speed until the CPU time is used up."""

from __future__ import annotations

import math
import statistics
from functools import cache

import pytest
from support.comparing import compare, counted
from support.shape_simulator import Cpu, Places, Program, World

from stackweight.timeline.distribution import percentiles
from stackweight.timeline.looped import Turns, looped

LOOPS = (
    (0.3, 0.0105, 0.5, 0.5), (0.3, 0.0105, 0.5, 0.85), (0.5, 0.01, 1.0, 0.65),
    (0.1, 0.003, 0.5, 0.5), (0.8, 0.01, 0.3, 0.5),
)  # fmt: skip
"""The limit, the CPU seconds of a request, their variation, and the share of the limit in use."""
LONG = (0.3, 0.04, 0.5, 0.5)
"""Requests that need more than the CPU time of a period."""


@cache
def played(limit: float, work: float, variation: float, use: float) -> list[float]:
    """Return the times of requests that one loop answers one after the other, in order."""
    world = World(7)
    cpu, line = Cpu(world, 1, limit * 0.1), Places(world, 1)
    rate = use * limit / work
    times: list[float] = []

    def request() -> Program:
        born = world.now
        yield line.ask()
        yield cpu.work(world.draw(work, variation))
        line.leave()
        times.append(world.now - born)

    until = 60_000 / rate
    world.arrivals(lambda _: rate, rate, until, lambda: world.start(request()))
    world.run(until)
    return sorted(times)


@pytest.mark.parametrize(("limit", "work", "variation", "use"), LOOPS)
def test_a_loop_answers_as_fast_as_was_played(
    limit: float, work: float, variation: float, use: float
) -> None:
    spread = variation**2
    found = looped(limit, work, spread, use, 0.1)
    times = played(limit, work, variation, use)
    assert work + found.delay == pytest.approx(statistics.fmean(times), rel=0.1)
    held = Turns.of(found, limit, work * 1000, spread, use, found.delay * 1000).part(
        work * 1000, work * 1000, spread
    )
    assert held.mean == pytest.approx((work + found.delay) * 1000, rel=0.02)
    (high,) = percentiles(held, (0.95,))
    assert high / 1000 == pytest.approx(times[int(0.95 * len(times))], rel=0.15)


def test_requests_longer_than_a_period_take_as_long_as_was_played() -> None:
    """Each stops itself, which goes with where in the period it starts. Taking the two for
    independent leaves the 95th percentile up to a fifth short; the average is right."""
    limit, work, variation, use = LONG
    found = looped(limit, work, variation**2, use, 0.1)
    times = played(*LONG)
    assert work + found.delay == pytest.approx(statistics.fmean(times), rel=0.1)
    turns = Turns.of(found, limit, work * 1000, variation**2, use, found.delay * 1000)
    (high,) = percentiles(turns.part(work * 1000, work * 1000, variation**2), (0.95,))
    assert high / 1000 == pytest.approx(times[int(0.95 * len(times))], rel=0.2)


def test_a_free_loop_is_as_fast_as_without_a_limit() -> None:
    """10 ms of work take 10 ms with 0.3 of a CPU, not 33."""
    found = looped(0.3, 0.01, 0.25, 0.05, 0.1)
    assert found.delay < 0.0005


def test_without_the_limit_it_is_the_queue_of_one_server() -> None:
    """The formula of Pollaczek and Khinchine, when a period's CPU time never runs out."""
    found = looped(0.999, 0.01, 0.25, 0.5, 0.1)
    assert found.delay == pytest.approx(0.4995 * 0.01 * 1.25 / 2 / 0.5005, rel=0.02)
    assert found.meets < 0.02


def test_nobody_waits_longer_than_at_a_loop_as_slow_as_the_limit() -> None:
    for limit, work, variation, use in (*LOOPS, LONG):
        spread = variation**2
        slow = work / limit * (1 + use * (1 + spread) / 2 / (1 - use))
        assert looped(limit, work, spread, use, 0.1).delay < slow - work


def test_a_fuller_loop_answers_later() -> None:
    delays = [looped(0.3, 0.01, 1.0, n / 100, 0.1).delay for n in range(5, 100, 3)]
    assert delays == sorted(delays)


def test_a_loop_visited_twice_is_waited_for_twice() -> None:
    found = looped(0.3, 0.01, 0.25, 0.7, 0.1)
    turns = Turns.of(found, 0.3, 10.0, 0.25, 0.7, found.delay * 1000)
    once, twice = turns.part(10.0, 10.0, 0.25), turns.part(20.0, 20.0, 0.25, 2.0)
    assert twice.mean == pytest.approx(2 * once.mean, rel=0.02)
    assert math.sqrt(twice.variance) < 2 * math.sqrt(once.variance)


@pytest.mark.parametrize("seed", range(7100, 7106))
def test_a_deployment_of_loops_answers_as_was_played(seed: int) -> None:
    """Random pods, limits and loads, from the definition file to the response time."""
    found = compare(counted("loops", seed, 8000))
    assert abs(found.times[0][0]) <= 0.15
    assert abs(found.breaks or 0.0) <= 0.05
    assert found.first
