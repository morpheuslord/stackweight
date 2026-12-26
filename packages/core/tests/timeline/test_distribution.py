"""Percentiles of sums, mixtures and the slowest of several, against exact answers."""

import math
import random

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stackweight.timeline.distribution import (
    Delayed,
    Fixed,
    Gamma,
    Mixed,
    Part,
    Sum,
    _distribution,
    fitted_percentile,
    gamma_quantile,
    gamma_share,
    percentiles,
    slowest,
    survival,
    time_quantiles,
)
from stackweight.timeline.queueing import erlang_c
from stackweight.timeline.sharing import Shared

LEVELS = (0.5, 0.95, 0.99)


def test_an_mm1_queue_has_exponential_percentiles() -> None:
    # Work of 10 ms at 85%: the time in the system is exponential with mean 10 / 0.15.
    whole = Sum((Gamma(10.0, 100.0), Delayed(0.85, 10 / 0.15)))
    mean = 10 / 0.15
    assert whole.mean == pytest.approx(mean)
    exact = [-math.log(1 - q) * mean for q in LEVELS]
    assert percentiles(whole, LEVELS) == pytest.approx(exact, rel=1e-4)
    assert survival(whole, mean) == pytest.approx(math.exp(-1), abs=1e-5)


def test_fixed_times_only_move_the_distribution() -> None:
    plain = percentiles(Gamma(20.0, 400.0), LEVELS)
    moved = percentiles(Sum((Fixed(50.0), Gamma(20.0, 400.0))), LEVELS)
    assert moved == pytest.approx([p + 50 for p in plain], rel=1e-4)
    assert percentiles(Fixed(5.0), LEVELS) == pytest.approx([5, 5, 5])


def test_a_mixture_matches_counting() -> None:
    rng = random.Random(4)
    part = Sum((Gamma(30.0, 90.0), Mixed(0.2, Gamma(100.0, 10000.0))))
    drawn = sorted(
        rng.gammavariate(10, 3) + (rng.expovariate(1 / 100) if rng.random() < 0.2 else 0)
        for _ in range(200_000)
    )
    exact = [drawn[int(q * len(drawn))] for q in LEVELS]
    assert percentiles(part, LEVELS) == pytest.approx(exact, rel=0.03)


def test_the_slowest_of_two_exponentials() -> None:
    both = slowest([Gamma(10.0, 100.0), Gamma(10.0, 100.0)])
    assert both.mean == pytest.approx(15.0, rel=0.01)
    assert both.variance == pytest.approx(125.0, rel=0.03)
    assert slowest([Fixed(3.0)]).mean == 3


def test_the_slowest_when_one_is_rare_and_long() -> None:
    """One in fifty waits for half a second, the others for 5 ms: the average is that of both."""
    rare = Mixed(0.02, Gamma(500.0, 500.0**2))
    both = slowest([rare, Gamma(5.0, 25.0)])
    # The larger of two exponential times is their sum less what the smaller one takes.
    longer = 500 + 5 - 1 / (1 / 500 + 1 / 5)
    assert both.mean == pytest.approx(0.98 * 5 + 0.02 * longer, rel=0.02)
    apart = slowest([Sum((Fixed(40.0), Gamma(10.0, 100.0))), Gamma(10.0, 100.0)])
    # Beyond the 40 ms both go on as before: the second does so for e^-4 of the requests.
    assert apart.mean == pytest.approx(50 + math.exp(-4) * 5, rel=0.002)
    assert math.sqrt(apart.variance) == pytest.approx(10, rel=0.03)


def test_gamma_helpers_are_consistent() -> None:
    for mean, variance in ((10.0, 100.0), (50.0, 100.0), (5.0, 200.0)):
        for level in LEVELS:
            time = gamma_quantile(mean, variance, level)
            assert gamma_share(mean, variance, time) == pytest.approx(level, abs=0.02)
    assert fitted_percentile(10.0, 0.0, 0.95) == pytest.approx(10.0)


@pytest.mark.parametrize(
    ("servers", "spread", "use", "counted"),
    [
        # Counted over 800,000 requests played through one machine that shares its CPUs, in
        # multiples of the average work: average, median, 95th and 99th percentile.
        (1, 1.0, 0.7, (3.33, 1.68, 12.14, 23.19)),
        (1, 1.0, 0.9, (9.98, 4.33, 38.67, 77.86)),
        (2, 2.25, 0.7, (1.98, 0.66, 8.28, 17.4)),
        (4, 0.25, 0.9, (2.96, 2.02, 8.54, 14.38)),
    ],
)
def test_a_shared_cpu_against_counting(
    servers: int, spread: float, use: float, counted: tuple[float, ...]
) -> None:
    busy = erlang_c(servers, use)
    stretch = busy / (servers * (1 - use))
    found = Shared.of(1.0, 1.0, spread, stretch, busy, servers, (1 + spread) / 2)
    assert found.mean == pytest.approx(1 + stretch, rel=1e-3)
    assert [found.mean, *percentiles(found, LEVELS)] == pytest.approx(counted, rel=0.08)


def test_a_step_that_takes_no_time_changes_nothing() -> None:
    """A network that is hardly used is such a step beside the work on a CPU."""
    work = Gamma(10.0, 25.0)
    nothing = Shared.of(0.0, 0.0, 0.25, 0.0, 1e-6, 1, 0.0)
    levels = (0.5, 0.95, 0.99)
    assert percentiles(Sum((work, nothing)), levels) == pytest.approx(percentiles(work, levels))


def test_a_quick_percentile_is_near_the_whole_distribution() -> None:
    busy = erlang_c(1, 0.8)
    for spread in (0.25, 1.0, 2.25):
        whole = Shared.of(1.0, 1.0, spread, busy / 0.2, busy, 1, (1 + spread) / 2)
        quick = time_quantiles(whole.mean, whole.variance, LEVELS)
        exact = percentiles(whole, LEVELS)
        assert quick[1:] == pytest.approx(exact[1:], rel=0.05)
        assert quick[0] == pytest.approx(exact[0], rel=0.3)


def halved(part: Part, level: float) -> float:
    """Return a percentile by looking at every half, as it is defined."""
    transform = part.transform()
    assert transform is not None
    guess = fitted_percentile(part.mean, part.variance, level, part.offset) - part.offset
    low, high = 0.0, max(guess, 1e-9)
    while _distribution(transform, high) < level:
        low, high = high, high * 1.6
    for _ in range(26):
        middle = (low + high) / 2
        if _distribution(transform, middle) >= level:
            high = middle
        else:
            low = middle
        if high - low <= 1e-4 * high:
            break
    return part.offset + high


@given(
    base=st.floats(0.5, 400),
    spread=st.floats(0.05, 6),
    chance=st.floats(0.001, 1),
    wait=st.floats(0.1, 5000),
    share=st.floats(0.01, 1),
)
@settings(max_examples=60, deadline=None)
def test_the_quick_search_finds_the_same_time_as_looking_at_every_half(
    base: float, spread: float, chance: float, wait: float, share: float
) -> None:
    part = Sum((Gamma(base, spread * base * base), Mixed(share, Delayed(chance, wait))))
    levels = (0.5, 0.95, 0.99)
    assert percentiles(part, levels) == [halved(part, level) for level in levels]
