"""Percentiles of sums, mixtures and the slowest of several, against exact answers."""

import math
import random

import pytest

from stackweight.timeline.distribution import (
    Delayed,
    Fixed,
    Gamma,
    Mixed,
    Sum,
    fitted_percentile,
    gamma_quantile,
    gamma_share,
    percentiles,
    slowest,
    survival,
)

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


def test_gamma_helpers_are_consistent() -> None:
    for mean, variance in ((10.0, 100.0), (50.0, 100.0), (5.0, 200.0)):
        for level in LEVELS:
            time = gamma_quantile(mean, variance, level)
            assert gamma_share(mean, variance, time) == pytest.approx(level, abs=0.02)
    assert fitted_percentile(10.0, 0.0, 0.95) == pytest.approx(10.0)
