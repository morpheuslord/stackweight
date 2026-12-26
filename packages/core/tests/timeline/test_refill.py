"""An emptied cache: how full it is, and how a slow database keeps it empty."""

from __future__ import annotations

import math

import pytest
import yaml
from support.modelled import model_from
from support.shapes import document, machines_named

from stackweight.timeline.profiles import Curve
from stackweight.timeline.refill import Refill, keys_that_fit, misses
from stackweight.timeline.schema import ColdCacheDef
from stackweight.timeline.simulate import simulate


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
        cold = cache.cold(1.0)
        cache.let_in(second + 1.0, 1.0, 50 * (0.1 + 0.9 * cold), 0.0, 0.0)
    assert cold == pytest.approx(0.05, abs=0.003)


def test_answers_that_are_a_minute_late_fill_it_a_minute_later() -> None:
    prompt, late = (Refill(600, 0.1, 0.8, 50) for _ in range(2))
    then: list[float] = []
    for second in range(300):
        then.append(prompt.cold(1.0))
        prompt.let_in(second + 1.0, 1.0, 10, 0.0, 0.0)
        now = late.cold(1.0)
        late.let_in(second + 1.0, 1.0, 10, 10 * min(second + 1.0, 60.0), 0.0)
        if second > 70:
            assert now == pytest.approx(then[second - 60], rel=0.02)


def test_what_is_refused_fills_nothing() -> None:
    cache = Refill(600, 0.1, 0.8, 50)
    for second in range(100):
        cache.cold(1.0)
        cache.let_in(second + 1.0, 0.0, 0.0, 0.0, 0.0)
    assert cache.cold(1.0) > 0.95


def test_answers_side_by_side_come_in_any_order() -> None:
    """With 60 on a shared CPU that ends one a second, some of the last to come end at once."""
    cache = Refill(600, 0.1, 0.8, 50)
    for second in range(120):
        cache.let_in(second + 1.0, 1.0, 1.0, 0.0, 60.0)
    # Each is answered after a time of its own, a minute on average.
    wanted = math.fsum(1 - math.exp(-(120 - s - 0.5) / 60) for s in range(120))
    assert cache.done == pytest.approx(wanted, rel=0.02)
    assert cache.done > 60, "standing in line, those of the first minute would be answered"


def test_popular_keys_are_back_although_most_queries_are_refused() -> None:
    """Every key by itself, 400 queries on a database that refuses what is more."""
    keys, per_s, ends = 2000, 4.4, 0.14
    weights = [k**-0.8 for k in range(1, keys + 1)]
    total = math.fsum(weights)
    chances = [w / total for w in weights]
    empty, there, under_way = [1.0] * keys, 400.0, [0.0] * keys
    cache = Refill(780, 0.095, 0.8, per_s)
    cache.at_work = there
    for second in range(0, 3000, 5):
        missing = math.fsum(p * e for p, e in zip(chances, empty, strict=True))
        passed = min(ends / (per_s * missing), 1.0)
        for k, p in enumerate(chances):  # queries for key k whose answer would bring it back
            gone = under_way[k] * 5 * ends / there
            under_way[k] += 5 * per_s * p * passed - gone
            empty[k] *= math.exp(-gone)
        found = 0.095 + 0.905 * cache.cold(5.0)
        if second > 300:
            assert found == pytest.approx(missing, rel=0.05)
        cache.let_in(second + 5.0, 5 * passed, 5 * ends, 0.0, there)
    assert found < 0.9


def test_answers_out_of_the_cache_do_not_wait_for_a_full_database() -> None:
    """One in ten misses and the database refuses two of three: Little's law gives the times."""
    query, room = 1.0, 40
    steps = [
        {"do": "compute", "time": "1ms"},
        {"do": "compute", "to": "aws_instance.db", "time": "1000ms", "share": 0.1, "on_miss": True},
    ]
    definition = document(
        {"go": {"rate": "30", "request": {"at": "aws_instance.api", "steps": steps}}},
        [
            {"target": "aws_instance.api", "vcpus": 8, "order": "shared"},
            {"target": "aws_instance.db", "vcpus": 1, "order": "shared", "queue_limit": room - 1},
        ],
    )
    model, _ = model_from(
        yaml.safe_dump(definition), [*machines_named("api", 1), *machines_named("db", 1)]
    )
    run = simulate(model, Curve(60.0, [1.0] * 60, False))
    served, mean = run.series.served[0][-1], run.series.mean[0][-1] / 1000
    assert served == pytest.approx(27 + 1 / query, rel=0.02)
    assert served * mean == pytest.approx(room, rel=0.05)


def test_a_cache_that_empties_later_slows_nobody_down_before() -> None:
    steps = [
        {"do": "compute", "time": "1ms"},
        {"do": "compute", "to": "aws_instance.db", "time": "1000ms", "share": 0.1, "on_miss": True},
    ]
    definition = document(
        {"go": {"rate": "30", "request": {"at": "aws_instance.api", "steps": steps}}},
        [
            {"target": "aws_instance.api", "vcpus": 8, "order": "shared"},
            {"target": "aws_instance.db", "vcpus": 1, "order": "shared", "queue_limit": 400},
        ],
    )
    model, _ = model_from(
        yaml.safe_dump(definition), [*machines_named("api", 1), *machines_named("db", 1)]
    )
    cold = ColdCacheDef(at=1800, warms_in=20_000, popularity=0.8)
    mean = simulate(model, Curve(10.0, [1.0] * 360, False), cold_cache=cold).series.mean[0]
    assert max(mean[180:]) > 8 * mean[0], "of the few answers now most waited for the database"
    assert mean[178] == pytest.approx(mean[0], rel=0.01), "but the queue there is as long"
