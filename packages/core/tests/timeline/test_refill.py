"""An emptied cache: how full it is, and how a slow database keeps it empty."""

from __future__ import annotations

import math

import pytest

from stackweight.timeline.refill import Refill, keys_that_fit, misses


@pytest.mark.parametrize("popularity", [0.0, 0.6, 0.8, 1.0, 1.3])
@pytest.mark.parametrize("requests", [0, 10, 1000, 100_000])
def test_misses_are_the_sum_over_every_key(popularity: float, requests: int) -> None:
    weights = [k**-popularity for k in range(1, 5001)]
    total = math.fsum(weights)
    wanted = sum(w / total * math.exp(-w / total * requests) for w in weights)
    assert misses(requests, 5000, popularity) == pytest.approx(wanted, abs=0.005)


def test_the_number_of_keys_follows_from_the_time_it_takes() -> None:
    share = misses(30_000, 8000, 0.8)
    assert keys_that_fit(share, 30_000, 0.8) == pytest.approx(8000, rel=0.02)


def test_95_percent_of_the_hits_are_back_after_the_time_given() -> None:
    cache = Refill(warms_in=600, usual=0.1, popularity=0.8, per_s=50)
    cold = 1.0
    for second in range(600):
        cold = cache.cold(float(second), 1.0)
        cache.let_in(second + 1.0, 1.0, 50 * (0.1 + 0.9 * cold), 0.0)
    assert cold == pytest.approx(0.05, abs=0.003)


def test_answers_that_are_a_minute_late_fill_it_a_minute_later() -> None:
    prompt, late = (Refill(600, 0.1, 0.8, 50) for _ in range(2))
    then: list[float] = []
    for second in range(300):
        then.append(prompt.cold(float(second), 1.0))
        prompt.let_in(second + 1.0, 1.0, 10, 0.0)
        now = late.cold(float(second), 1.0)
        late.let_in(second + 1.0, 1.0, 10, 10 * min(second + 1.0, 60.0))
        if second > 70:
            assert now == pytest.approx(then[second - 60], rel=0.02)


def test_what_is_refused_fills_nothing() -> None:
    cache = Refill(600, 0.1, 0.8, 50)
    for second in range(100):
        cache.cold(float(second), 1.0)
        cache.let_in(second + 1.0, 0.0, 0.0, 0.0)
    assert cache.cold(100.0, 1.0) > 0.95
