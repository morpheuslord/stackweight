"""A long step gives the figures of short ones: what happens within it happens in its time."""

from __future__ import annotations

import math
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from support.dispatch_simulator import Fleet
from support.dispatched import model_for

from stackweight.timeline.finer import rows_of
from stackweight.timeline.model import LoadModel
from stackweight.timeline.profiles import Curve, curve_of
from stackweight.timeline.rules import hpa_defaults
from stackweight.timeline.scaling import Scaling
from stackweight.timeline.schema import ShapeDef
from stackweight.timeline.simulate import Run, simulate

HOUR = 3600.0
POINTS = [(0, 1), (2, 1), (2.2, 4), (5, 4), (5.2, 1), (8, 1)]
GROUPS = {
    "pods": (hpa_defaults(2, 20), 20.0),
    "machines": (Scaling("group", 2, 20, target=50, period=60, points_out=3, points_in=15), 90.0),
}


def scaling(rule: Scaling, ready_after: float) -> LoadModel:
    """Return a group of machines that are 40% busy at the usual load."""
    fleet = Fleet((2,), algorithm="round_robin", work=0.1)
    model = model_for(fleet, fleet.capacity * 0.4)
    pool = model.pools[0]
    pool.group.scaling, pool.group.ready_after = rule, ready_after
    return model


def shape(step: float, points: list[tuple[float, float]] | None = None) -> Curve:
    given: dict[str, Any] = {
        "kind": "points", "points": [(h * HOUR, v) for h, v in points or POINTS],
        "duration": "8h", "step": step, "repeats": False,
    }  # fmt: skip
    return curve_of(ShapeDef.model_validate(given))


def figures(run: Run) -> tuple[float, float, float]:
    """Return the average count that is paid for, response time, and share of errors."""
    series, came = run.series, sum(run.series.offered[0])
    weighed = zip(series.offered[0], series.mean[0], series.errors[0], strict=True)
    sums = [math.fsum(x) for x in zip(*((n * m, n * e) for n, m, e in weighed), strict=True)]
    pool = next(iter(run.changes))
    return math.fsum(series.billed[pool]) / len(run.times), sums[0] / came, sums[1] / came


@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.parametrize("step", [60, 300, 1800])
def test_a_rise_within_a_step_is_followed_as_in_short_ones(group: str, step: float) -> None:
    model = scaling(*GROUPS[group])
    short, long = (simulate(model, shape(s)) for s in (20, step))
    count, time, errors = figures(long)
    exact = figures(short)
    assert count == pytest.approx(exact[0], rel=0.01)
    assert time == pytest.approx(exact[1], rel=0.05)
    assert errors == pytest.approx(exact[2], abs=0.002)
    changes = [[(c.before, c.after) for c in next(iter(r.changes.values()))] for r in (short, long)]
    assert changes[0] == changes[1]
    assert len(long.times) == 8 * HOUR / step
    assert all(len(row) == len(long.times) for row in long.series.ready)


def test_a_group_that_stays_plays_whole_steps() -> None:
    """Without scaling a step is one step, whatever its length."""
    model = scaling(*GROUPS["pods"])
    for pool in model.pools:
        pool.group.scaling = None
    run = simulate(model, shape(1800))
    plain = Curve(1800, shape(1800).values, repeats=False)
    assert run.series.mean == simulate(model, plain).series.mean


@given(
    step=st.sampled_from([20, 60, 120, 480, 1800, 7200]),
    levels=st.lists(st.floats(0, 9), min_size=3, max_size=6),
)
def test_the_parts_of_a_step_average_to_it(step: float, levels: list[float]) -> None:
    curve = shape(step, [(8 * n / (len(levels) - 1), v) for n, v in enumerate(levels)])
    both = curve.halved() if len(curve.values) % 2 == 0 else curve
    for one in (curve, curve.over(2.5), both):
        for n, value in enumerate(one.values):
            rows = rows_of([one], n)
            assert math.fsum(r[0] for r in rows) / len(rows) == pytest.approx(value, abs=1e-9)
    assert both.duration_s == pytest.approx(curve.duration_s)
