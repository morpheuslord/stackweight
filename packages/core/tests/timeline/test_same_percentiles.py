"""A flat load over time has the percentiles of the steady state."""

from __future__ import annotations

import pytest
from support import shapes
from support.modelled import model_from

from stackweight.timeline.profiles import Curve
from stackweight.timeline.simulate import simulate
from stackweight.timeline.steady import steady_latency


@pytest.mark.parametrize(("kind", "seed"), [("pods", 1), ("pods", 4), ("mixed", 2), ("mixed", 5)])
def test_a_flat_load_answers_as_the_steady_state(kind: str, seed: int) -> None:
    shape = shapes.draw(kind, seed)
    model, _ = model_from(shape.text(0.6 * shape.full), shape.resources)
    entries = steady_latency(model, [a.rate for a in model.actions], "average")
    series = simulate(model, Curve(60.0, [1.0] * 10, False)).series
    for entry, median, high in zip(entries, series.p50, series.p95, strict=True):
        assert median[-1] == pytest.approx(entry.p50_ms, rel=0.1)
        assert high[-1] == pytest.approx(entry.p95_ms, rel=0.1)
