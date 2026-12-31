"""A load that rises faster than a group grows: how long answers take until the new ones serve.

How long that lasts is chance, because nobody lines a load up with the moments at which a platform
looks at its metrics. The referee plays each spike with many such moments, request by request
(:mod:`support.autoscalers`).
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import replace
from functools import lru_cache, partial
from statistics import fmean

import pytest
from support import scaling_code as code
from support.autoscalers import AwsGroup, PodAutoscaler, PodMetric, Tracking
from support.estimating import resource
from support.fleet import Balancer, Fleet
from support.modelled import model_from
from support.scaling_scenes import Part, Scene, evaluate, parsed
from support.scaling_scenes import played as runs_of
from support.scenes_machines import ECS, definition, fleet
from support.scenes_pods import WEB, pods
from support.shape_simulator import Counted, World

from stackweight.timeline.profiles import Curve
from stackweight.timeline.result import Timeline, series_of
from stackweight.timeline.rules import hpa_defaults
from stackweight.timeline.scaling import Scaling, Step
from stackweight.timeline.simulate import Luck, Run, simulate
from stackweight.timeline.tracker import Standing, Tracker

WORK_S, READY_S, USUAL = 0.02, 5.0, 25.0
"""CPU time of a request, the start of a pod, and requests a second, of which a pod can do 50."""
AT, LASTS, STEP, RUNS = 45.0, 110.0, 5.0, 20
TEXT = f"""
version: 1
drivers: {{rate: {{kind: count, value: {USUAL}}}}}
actions:
  go: {{rate: drivers.rate, request: {{at: aws_instance.web, steps: [
    {{do: compute, time: {1000 * WORK_S}ms}}]}}}}
runtime: [{{target: aws_instance.web, vcpus: 1, order: ORDER, variability: 0.5, instances: 2}}]
clients: {{timeout: 1h}}
"""
RULE = replace(hpa_defaults(2, 10), metric="cpu", target=60.0)


def said(times: float, order: str = "in_order") -> tuple[Run, Timeline]:
    """Return what the model says about a spike to so many times the usual load."""
    model, _ = model_from(TEXT.replace("ORDER", order), [resource("aws_instance.web")])
    model.pools[0].group.scaling = RULE
    model.pools[0].group.ready_after = READY_S
    curve = Curve(STEP, [1.0 if n * STEP < AT else times for n in range(int(LASTS / STEP))], False)
    run = simulate(model, curve)
    early, late = (simulate(model, curve, luck=luck).series for luck in (-1.0, 1.0))
    run.luck = Luck(run.series, early, late)
    return run, series_of(model, run, curve, "points")


@lru_cache
def played(times: float, seed: int) -> tuple[Sequence[float], Sequence[float], float]:
    """Return when requests came, what each took in ms, and when the first new pod served."""
    world = World(seed)
    fleet = Fleet(world, count=2, cores=1, quota=1.0, host_cores=1, work=WORK_S, waiting=10**6,
                  ready_after=READY_S, spread=0.5, balancer=Balancer(), in_order=True)  # fmt: skip
    PodAutoscaler(fleet, 2, 10, (PodMetric("cpu", 60.0, 1.0),)).begin()
    counted = Counted(begun=0.0)
    world.arrivals(lambda t: USUAL * (1.0 if t < AT else times), USUAL * times, LASTS,
                   lambda: world.start(fleet.request(counted)))  # fmt: skip
    world.run(LASTS + 40)
    joined = next(t for t, count in fleet.served.counts if count > 2)
    return counted.started, [1000 * t for t in counted.times], joined


def p95(times: float, seed: int, begin: float) -> float:
    came, took, _ = played(times, seed)
    here = sorted(ms for t, ms in zip(came, took, strict=True) if begin <= t < begin + STEP)
    return here[int(0.95 * len(here))]


@pytest.mark.parametrize("rises", [60.0, 63.0, 66.0, 69.0, 72.0])
def test_a_control_loop_notices_a_rise_after_the_same_time_whenever_it_comes(rises: float) -> None:
    """The average of 15 s passes 55% some seconds after the load, half a look before the next."""
    tracker, now = Tracker(RULE, phase=0.5), 0.0
    while now < 150:
        now += 1.0
        tracker.take(now, 1.0, 25.0 if now <= rises else 100.0, 0.0, 2)
        while tracker.due <= now:
            due = tracker.due
            tracker.read(Standing(counted=2, ready=2, wanted=2))
            if tracker.over:
                # It takes (66 - 25) / (100 - 25) of 15 s until the average is over the target and
                # its tolerance, then half of 15 s until somebody reads it. Figures are 15 s old.
                assert due - rises == pytest.approx(8.2 + 7.5 + 15, abs=1.1)
                return
    pytest.fail("it never asks for more")


@pytest.mark.parametrize("before", [25.0, 40.0])
@pytest.mark.parametrize("rises", [600.0, 615.0, 630.0, 645.0])
def test_an_alarm_goes_off_after_the_same_time_whenever_the_load_comes(
    before: float, rises: float
) -> None:
    """The first minute whose average is over 60% has enough of the higher load in it.

    With 40% before and all of the CPU after, that is a third of a minute. A minute that has less of
    it when it ends says nothing, and the next one ends a minute later.
    """
    rule = Scaling(name="alarm", min=2, max=9, steps=(Step(60, add=1),), points_out=2, delay=120)
    tracker, now = Tracker(rule, phase=0.5), 0.0
    dice = random.Random(5)
    real = []
    for _ in range(4000):
        ends = 60 * dice.random()  # this long after the rise the first minute ends
        while before + (100 - before) * min(ends / 60, 1.0) <= 60:
            ends += 60
        real.append(ends + 60 + 120)
    while now < 1200:
        now += 15.0
        tracker.take(now, 15.0, before if now <= rises else 100.0, 0.0, 2)
        while tracker.due <= now:
            due = tracker.due
            tracker.read(Standing(counted=2, ready=2, wanted=2))
            if tracker.over == 2:
                assert due - rises == pytest.approx(fmean(real), abs=2)
                return
    pytest.fail("it never goes off")


@pytest.mark.parametrize("times", [5.0, 7.0])
def test_new_instances_come_when_they_do_on_average(times: float) -> None:
    real = fmean(played(times, seed)[2] for seed in range(RUNS))
    run, _ = said(times)
    there = next(n * STEP for n, count in enumerate(run.series.ready[0]) if count > 2)
    assert there == pytest.approx(real, abs=STEP)


@pytest.mark.parametrize("times", [5.0, 7.0])
def test_the_range_of_a_spike_covers_when_it_is_noticed(times: float) -> None:
    """Eight of ten runs are to be inside, from the rise until the last queue has gone."""
    _, timeline = said(times)
    action = timeline.actions[0]
    assert action.p95_low_ms is not None
    assert action.p95_high_ms is not None
    inside = [
        action.p95_low_ms[n] <= p95(times, seed, n * STEP) <= action.p95_high_ms[n]
        for n in range(int(AT / STEP), int(AT / STEP) + 8)
        for seed in range(RUNS)
    ]
    assert fmean(inside) >= 0.75


@pytest.mark.parametrize("order", ["in_order", "shared"])
def test_new_instances_leave_the_queue_where_it_is(order: str) -> None:
    """Who is sent to an old instance waits for its whole queue, the others don't wait at all."""
    series = said(6.0, order)[0].series
    n = next(n for n, count in enumerate(series.ready[0]) if count > 2)
    old = 2 / series.ready[0][n]
    assert old <= 0.5
    assert series.p95[0][n] > 0.9 * series.mean[0][n] / old


def test_a_queue_that_is_worked_off_has_a_range() -> None:
    """The group has room again when others join, but the old instances are still full."""
    run, timeline = said(6.0, "shared")
    action, part = timeline.actions[0], run.series.beside[0][0]
    here = [n for n, one in enumerate(part) if one.left > 0 and one.older > 0.1]
    assert here
    assert action.p95_low_ms is not None
    assert action.p95_high_ms is not None
    for n in here:
        assert action.p95_low_ms[n] < 0.9 * action.p95_ms[n]
        assert action.p95_high_ms[n] > 1.1 * action.p95_ms[n]


def test_the_percentiles_after_a_spike_are_those_of_a_run() -> None:
    """At the same moment: with the new pods there, while the old ones still have a queue."""
    series = said(6.0)[0].series
    n = next(n for n, count in enumerate(series.ready[0]) if count > 2)
    ratio = fmean(series.p95[0][n + k] / series.mean[0][n + k] for k in range(2))
    real = []
    for seed in range(RUNS):
        came, took, joined = played(6.0, seed)
        here = sorted(
            ms for t, ms in zip(came, took, strict=True) if joined + 1 <= t < joined + 1 + STEP
        )
        real.append(here[int(0.95 * len(here))] / fmean(here))
    assert ratio == pytest.approx(fmean(real), rel=0.15)


def test_who_brings_more_work_waits_longer_in_a_crowd_at_a_cpu_limit() -> None:
    """The threads of a container share its CPU time, however many there are.

    Work that is three times as long is there three times as long beside the same crowd. Behind a
    crowd in a line everybody would wait the same.
    """
    files = {"k8s/app.yaml": code.deployment(limit='"1"'), "k8s/service.yaml": code.service()}
    crowd = Scene(
        "a crowd at a CPU limit", "", files,
        definition(WEB, 6.0, work=0.1, ready=5.0, waiting=60),
        6.0, ((0.0, 1.0), (300.0, 1.0), (310.0, 5.0), (900.0, 5.0)),
        (Part(WEB, partial(pods, work=0.1, waiting=60, ready_after=5.0)),), step=30.0,
    )  # fmt: skip
    timeline = evaluate(parsed(crowd), crowd.text).timeline
    assert timeline is not None
    action, n = timeline.actions[0], 20  # the places are taken for minutes by then
    real = []
    for stage in runs_of(crowd, 8):
        counted = stage.counted
        here = sorted(
            t for at, t in zip(counted.started, counted.times, strict=True) if n <= at / 30 < n + 1
        )
        real.append(here[int(0.95 * len(here))] / fmean(here))
    assert action.mean_ms[n] > 5000
    assert action.p95_ms[n] / action.mean_ms[n] == pytest.approx(fmean(real), rel=0.15)


def test_a_group_that_grows_by_chance_has_the_range_of_both_counts() -> None:
    """Two tasks at 39% of a target of 40% are three or more now and then, and nobody knows when.

    With three the spike makes hardly a queue. With two it lasts for minutes.
    """
    given = {"cores": 1, "quota": 1.0, "host_cores": 2, "work": 0.2, "ready_after": 100.0}
    spike = Scene(
        "tasks that come and go", "",
        {"main.tf": code.fargate(code.ecs_policy("ECSServiceAverageCPUUtilization", 40, 300, 60))},
        definition(ECS, 3.9, work=0.2, ready=100, waiting=5000), 3.9,
        ((0.0, 1.0), (300.0, 1.0), (310.0, 3.6), (900.0, 3.6)),
        (Part(ECS, partial(fleet, count=2, waiting=5000, **given),
              lambda f, slow: AwsGroup(f, 2, 10, (Tracking("cpu", 40.0),), one_by_one=slow,
                                       cooldown_out=60.0, cooldown_in=300.0)),),
        before=5400.0, step=30.0,
    )  # fmt: skip
    timeline = evaluate(parsed(spike), spike.text).timeline
    assert timeline is not None
    action, n = timeline.actions[0], 14  # two minutes into the spike, before any new one serves
    assert action.p95_low_ms is not None
    assert action.p95_high_ms is not None
    counts, inside = set(), []
    for stage in runs_of(spike, 12):
        served = [count for at, count in stage.fleets[0].served.counts if at <= 300.0]
        counts.add(served[-1])
        here = sorted(
            1000 * t for at, t in zip(stage.counted.started, stage.counted.times, strict=True)
            if n <= at / 30 < n + 1
        )  # fmt: skip
        inside.append(action.p95_low_ms[n] <= here[int(0.95 * len(here))] <= action.p95_high_ms[n])
    assert counts >= {2, 3}
    assert fmean(inside) >= 0.75
