"""A long step gives the figures of short ones: what happens within it happens in its time."""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from support import scaling_code as code
from support.dispatch_simulator import Fleet
from support.dispatched import model_for
from support.large import quickest
from support.played import play, pool_of

import stackweight.timeline.simulate as simulation
from stackweight.timeline.finer import rows_of, spread_out
from stackweight.timeline.model import LoadModel
from stackweight.timeline.profiles import Curve, curve_of
from stackweight.timeline.rules import hpa_defaults
from stackweight.timeline.scaling import Limit, Scaling, Step, StepIn
from stackweight.timeline.schema import ShapeDef
from stackweight.timeline.simulate import Happening, Run, simulate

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


def pods_of_keda(tmp_path: Path, rate: float, work: str, aim: int, load: str) -> float:
    """Return the average count of workers that take one message at a time, from 2 to 40."""
    worker = "kubernetes.kubernetes_deployment.shop/worker"
    queue = f"{{queueURL: https://sqs/jobs, queueLength: '{aim}'}}"
    trigger = f"- {{type: aws-sqs-queue, metadata: {queue}}}"
    files = {
        "main.tf": 'resource "aws_sqs_queue" "jobs" { name = "jobs" }\n',
        "app.yaml": code.deployment("worker", cpu='"1"', limit='"2"')
        + "---" + code.scaled_object(trigger, name="worker", least=2, most=40),
    }  # fmt: skip
    text = f"""
version: 1
drivers: {{rate: {{kind: rate, value: {rate}, every: second}}}}
actions:
  go:
    rate: drivers.rate
    runs_on: {worker}
    request: {{steps: [{{do: queue_message, to: aws_sqs_queue.jobs, times: 0, wait: 0ms}},
                      {{do: compute, time: {work}}}]}}
runtime: [{{target: {worker}, concurrency: 1, ready_after: 0}}]
load_profile: {{duration: 8h, {load}}}
"""
    changes = pool_of(play(tmp_path, files, text), "worker").changes
    ends = [at for at, *_ in changes[1:]] + [8 * HOUR]
    lasted = (end - at for (at, *_), end in zip(changes, ends, strict=True))
    whole = [n * s for (_, _, n, _), s in zip(changes, lasted, strict=True)]
    return (changes[0][1] * changes[0][0] + math.fsum(whole)) / (8 * HOUR)


@pytest.mark.parametrize("step", [10, 120, 600])
def test_a_queue_is_looked_at_closely_after_every_change(tmp_path: Path, step: int) -> None:
    """Two workers do seven messages a second. With eight a second they are three for a while."""
    load = f"kind: points, step: {step}, points: [[0, 0.5], [3600, 0.5], [7200, 1], [28800, 1]]"
    # Message by message, KEDA's own loop runs 3.42 pods on average.
    assert pods_of_keda(tmp_path, 8, "285ms", 10, load) == pytest.approx(3.42, rel=0.05)


def test_a_short_queue_goes_up_and_down_by_chance(tmp_path: Path) -> None:
    """Five messages are at work on average, but the most at any reading of five minutes counts.

    Message by message KEDA runs 10.6 of them. Without chance they were 7.9.
    """
    load = "kind: points, points: [[0, 1], [28800, 1]]"
    assert pods_of_keda(tmp_path, 5, "1s", 1, load) == pytest.approx(10.6, rel=0.12)


@pytest.mark.parametrize("step", [120, 600])
def test_response_times_are_looked_at_closely_after_every_change(step: float) -> None:
    """One instance too few and they rise tenfold within a minute."""
    rule = Scaling("group", 1, 20, metric="response_time_p95", target=800, period=10, points_in=5,
                   scale_in_ratio=0.9, window_in=300, out_limits=(Limit(15, count=1),),
                   in_limits=(Limit(60, share=0.1),))  # fmt: skip
    model = scaling(rule, 0.0)
    load = [(0.0, 1.0), (4.0, 4.0), (8.0, 1.0)]
    count, time, _ = figures(simulate(model, shape(step, load)))
    exact = figures(simulate(model, shape(10, load)))
    assert count == pytest.approx(exact[0], rel=0.08)
    assert time == pytest.approx(exact[1], rel=0.15)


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


# Steps that are played together ----------------------------------------------------------------


def fleet_of(kind: str) -> Fleet:
    if kind == "zones":
        return Fleet((3, 1), algorithm="round_robin", cross_zone=False, balancers=2)
    if kind == "staying":
        return Fleet((4,), algorithm="round_robin", session=300.0, clients=200)
    return Fleet((4,), algorithm="round_robin")


@pytest.mark.parametrize("scales", [False, True])
@pytest.mark.parametrize("kind", ["in turn", "zones", "staying"])
def test_steps_played_together_give_the_figures_of_each(
    kind: str, scales: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    fleet = fleet_of(kind)
    model = model_for(fleet, fleet.capacity * 0.35)
    if scales:
        model.pools[0].group.scaling = replace(hpa_defaults(2, 20), target=50.0)
        model.pools[0].group.ready_after = 20.0
    day = curve_of(ShapeDef.model_validate({"kind": "day", "peak": 2, "step": 60}))
    quick = simulate(model, day).series
    monkeypatch.setattr(simulation, "_AT_EASE", 0.0)
    each = simulate(model, day).series
    for n, (fast, slow) in enumerate(zip(quick.by_action[0], each.by_action[0], strict=True)):
        assert len(fast) == len(slow) == 1440
        assert math.fsum(fast) == pytest.approx(math.fsum(slow), rel=0.005, abs=0.01)
        if not scales:
            # Percentiles at unlike instances are worked out for some moments, not for all.
            assert fast == pytest.approx(slow, rel=0.005 if n < 5 else 0.05, abs=0.003)
    assert math.fsum(quick.billed[0]) == pytest.approx(math.fsum(each.billed[0]), rel=0.005)
    assert max(quick.p95[0]) == pytest.approx(max(each.p95[0]), rel=0.005 if not scales else 0.02)


def test_what_happens_at_once_is_not_played_together() -> None:
    fleet = fleet_of("in turn")
    model = model_for(fleet, fleet.capacity * 0.3)
    load = Curve(60, [1.0] * 100 + [1.5] * 3 + [1.0] * 100, repeats=False)
    run = simulate(model, load, happenings=[Happening((0,), 1800, 1860, 0.5, 1.0)])
    cpu = model.pools[0].cpu
    assert cpu is not None
    use = run.series.use[cpu]
    assert [round(u, 3) for u in use[28:33]] == [0.3, 0.3, 0.6, 0.3, 0.3]
    assert [round(u, 3) for u in use[98:105]] == [0.3, 0.3, 0.45, 0.45, 0.45, 0.3, 0.3]


def test_a_group_that_shrinks_too_far_is_not_played_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every second look at 60 to 80% leaves one instance with a third too much work."""
    rule = Scaling("steps", 1, 8, steps=(Step(85, add=2),), in_steps=(StepIn(80, remove=2),),
                   under=80, period=60, points_in=3, cooldown_out=600)  # fmt: skip
    model = scaling(rule, 0.0)
    load = Curve(5, [1.6] * 1440, repeats=False)
    quick = simulate(model, load).series
    monkeypatch.setattr(simulation, "_AT_EASE", 0.0)
    each = simulate(model, load).series
    assert max(each.errors[0]) > 0.2
    for came, tries, served, failed in zip(
        quick.offered[0], quick.attempts[0], quick.served[0], quick.errors[0], strict=True
    ):
        assert 0 <= failed <= 1
        assert tries >= came * (1 - 1e-6)
        assert served + came * failed == pytest.approx(came, rel=1e-4)
    assert math.fsum(quick.errors[0]) == pytest.approx(math.fsum(each.errors[0]), rel=0.02)


def test_a_line_through_long_steps_keeps_percentiles_in_order() -> None:
    """The slowest requests begin to wait in the second play, and no figure falls before that."""
    fleet = fleet_of("in turn")
    series = simulate(model_for(fleet, fleet.capacity * 0.3), Curve(60, [1.0] * 3, False)).series
    series.errors[0][:] = [0.0, 0.0008, 0.0008]
    series.attempts[0][1:] = [1.02 * came for came in series.offered[0][1:]]
    for column, figures in ((series.p50, [10.0, 10.0, 10.0]), (series.p95, [10.0, 11.0, 12.0]),
                            (series.p99, [10.0, 10.5, 12.0])):  # fmt: skip
        column[0][:] = figures
    spread_out(series, [4, 1, 1])
    assert series.p50[0] == [10.0] * 6
    assert series.p95[0][:2] == [10.0, 10.0]
    assert min(series.errors[0]) == 0
    assert series.attempts[0][:2] == series.offered[0][:2]
    for half, most, nearly_all in zip(series.p50[0], series.p95[0], series.p99[0], strict=True):
        assert half <= most <= nearly_all


@pytest.mark.perf
@pytest.mark.no_cover
@pytest.mark.parametrize(("kind", "most"), [("in turn", 0.3), ("zones", 0.8), ("staying", 0.7)])
def test_a_day_of_unlike_instances_is_quick(kind: str, most: float) -> None:
    fleet = fleet_of(kind)
    model = model_for(fleet, fleet.capacity * 0.35)
    day = curve_of(ShapeDef.model_validate({"kind": "day", "step": 60}))
    took, _ = quickest(lambda: simulate(model, day), runs=5)
    assert took < most
