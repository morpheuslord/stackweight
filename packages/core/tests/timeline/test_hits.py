"""Percentiles of answers of which a cache gives some."""

from __future__ import annotations

import random

import pytest
import yaml
from support.modelled import model_from
from support.shapes import document, machines_named

from stackweight.timeline.hits import Halves
from stackweight.timeline.profiles import Curve
from stackweight.timeline.simulate import simulate
from stackweight.timeline.steady import steady_latency

LEVELS = (0.5, 0.95, 0.99)


@pytest.mark.parametrize("share", [0.01, 0.04, 0.1, 0.3, 0.52, 0.9])
def test_the_quantiles_are_those_of_both_halves_drawn(share: float) -> None:
    dice = random.Random(3)
    halves = Halves(share, (100.0, 5000.0), (4.0, 8.0))  # gamma times of shape 2
    drawn = sorted(
        dice.gammavariate(2, 50) if dice.random() < share else dice.gammavariate(2, 2)
        for _ in range(200_000)
    )
    mean = share * 100 + (1 - share) * 4
    for level, found in zip(LEVELS, halves.quantiles(mean, LEVELS), strict=True):
        assert found == pytest.approx(drawn[int(level * len(drawn))], rel=0.04)


@pytest.mark.parametrize("share", [0.02, 0.15, 0.7])
def test_over_time_a_cached_page_takes_as_long_as_in_the_steady_state(share: float) -> None:
    steps = [
        {"do": "compute", "time": "2ms"},
        {"do": "compute", "to": "aws_instance.db", "time": "40ms", "share": share, "on_miss": True},
    ]
    definition = document(
        {"go": {"rate": str(0.6 * 25 / share), "request": {"at": "aws_instance.api",
                                                          "steps": steps}}},
        [{"target": "aws_instance.api", "vcpus": 8, "order": "shared"},
         {"target": "aws_instance.db", "vcpus": 1, "order": "shared"}],
    )  # fmt: skip
    model, _ = model_from(
        yaml.safe_dump(definition), [*machines_named("api", 1), *machines_named("db", 1)]
    )
    steady = steady_latency(model, [a.rate for a in model.actions], "average")[0]
    series = simulate(model, Curve(60.0, [1.0] * 5, False)).series
    # With one curve for both the median was a tenth of a hit's, or less.
    assert series.p50[0][-1] == pytest.approx(steady.p50_ms, rel=0.18)
    assert series.p95[0][-1] == pytest.approx(steady.p95_ms, rel=0.12)
