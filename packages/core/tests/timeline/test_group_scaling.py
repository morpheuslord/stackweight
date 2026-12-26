"""A group with several rules, limits, plans, a pool, a forecast or no instances at all."""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence
from dataclasses import replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stackweight.timeline.calendar import MONDAY, Agenda, agenda_of
from stackweight.timeline.rules import hpa_defaults
from stackweight.timeline.scaler import Scaler
from stackweight.timeline.scaling import (
    Forecast,
    Idle,
    Limit,
    Plan,
    Scaling,
    Step,
    StepIn,
    WarmPool,
)

HOUR = 3600.0
RULE = Scaling(
    name="test", min=2, max=20, target=50.0, period=60.0, points_out=2, points_in=5,
    scale_in_ratio=0.9,
)  # fmt: skip
REQUESTS = replace(RULE, metric="requests", target=10.0)
type Load = Callable[[float], Sequence[float]]


def play(scaler: Scaler, load: Load, seconds: float, step: float = 60.0) -> list[float]:
    """Feed each rule its share of ``load``: the figure of the whole group at a moment."""
    ready = []
    for n in range(round(seconds / step)):
        now = n * step
        scaler.arrive(now, step)
        ready.append(scaler.ready)
        each = [total / max(scaler.ready, 1.0) for total in load(now)]
        scaler.observe(now + step, step, each)
    return ready


def planned(rule: Scaling, *plans: Plan, start: float = 2, hours: float = 24) -> Scaler:
    rule = replace(rule, plans=plans)
    agenda = agenda_of(plans, MONDAY, 0.0, hours * HOUR)
    return Scaler(rule, ready_after=120.0, ready=start, agenda=agenda)


# Several rules -----------------------------------------------------------------------------------


def test_the_rule_that_asks_for_most_wins() -> None:
    scaler = Scaler(replace(RULE, also=(REQUESTS,)), 60.0, 2)
    play(scaler, lambda _: (180, 75), 600)
    # 180% of a CPU at 50% needs 3.6 instances, 75 requests a second at 10 each need 7.5.
    assert scaler.changes[0].after == 8
    assert scaler.changes[0].why == "requests"


def test_instances_go_only_when_no_rule_needs_them() -> None:
    needs = Scaler(replace(RULE, also=(REQUESTS,)), 60.0, 8)
    play(needs, lambda _: (50, 78), 3600)
    assert needs.ready == 8, "the requests need every one of them"
    frees = Scaler(replace(RULE, also=(REQUESTS,)), 60.0, 8)
    play(frees, lambda _: (50, 35), 3600)
    assert frees.ready == 4, "the CPU would do with one, the requests with four"


def test_a_rule_that_never_removes_has_no_say_in_it() -> None:
    only_out = replace(REQUESTS, in_select="off")
    scaler = Scaler(replace(RULE, also=(only_out,)), 60.0, 8)
    play(scaler, lambda _: (150, 78), 360)
    assert [c.after for c in scaler.changes] == [3]


def test_a_metric_that_can_not_be_told_stops_removing_but_not_adding() -> None:
    down = Scaler(replace(RULE, also=(REQUESTS,)), 60.0, 8)
    up = Scaler(replace(RULE, also=(REQUESTS,)), 60.0, 2)
    for n in range(60):
        for scaler, cpu in ((down, 10.0), (up, 90.0 if n < 9 else 45.0)):
            scaler.arrive(n * 60.0, 60.0)
            scaler.observe(n * 60.0 + 60.0, 60.0, [cpu, None])
    assert down.ready == 8
    assert up.ready > 2


def test_an_alarm_of_its_own_removes_without_asking_the_others() -> None:
    """Two step policies on AWS: more over 70% CPU, one less under 20 requests a second each."""
    out = replace(RULE, target=None, steps=(Step(70, add=2),))
    less = replace(REQUESTS, target=None, in_steps=(StepIn(20, remove=1),), alone=True, points_in=3)
    scaler = Scaler(replace(out, also=(less,)), 60.0, 4)
    play(scaler, lambda _: (4 * 50, 4 * 15), 240)
    assert scaler.ready == 3


def test_steps_down_take_more_the_lower_the_metric() -> None:
    steps = (StepIn(40, remove=1), StepIn(20, percent=50), StepIn(5, to=3))
    rule = replace(RULE, target=None, in_steps=steps, points_in=1)
    for value, after in ((30, 9), (10, 5), (2, 3)):
        scaler = Scaler(rule, 60.0, 10)
        scaler.observe(60.0, 60.0, [float(value)])
        assert scaler.ready == after


# The HPA -----------------------------------------------------------------------------------------


class Controller:
    """The loop of the Kubernetes controller, written down from its source.

    ``desiredReplicas`` of the replica calculator, then ``stabilizeRecommendationWithBehaviors``
    and ``convertDesiredReplicasWithBehaviorRate`` (pkg/controller/podautoscaler/horizontal.go).
    """

    def __init__(self, rule: Scaling, targets: Sequence[float], pods: int) -> None:
        self.rule, self.targets, self.pods = rule, targets, pods
        self.said: list[tuple[float, int]] = [(-1e9, pods)]
        self.events: list[tuple[float, int]] = []

    def look(self, now: float, totals: Sequence[float]) -> None:
        rule, pods = self.rule, self.pods
        asked = []
        for total, target in zip(totals, self.targets, strict=True):
            ratio = total / pods / target
            within = rule.tolerance if ratio > 1 else rule.tolerance_in
            within = rule.tolerance if within is None else within
            asked.append(pods if abs(ratio - 1) <= within else math.ceil(ratio * pods - 1e-9))
        wanted = max(asked)
        self.said.append((now, wanted))
        up = min(n for at, n in self.said if at > now - rule.window_out or at == now)
        down = max(n for at, n in self.said if at > now - rule.window_in or at == now)
        steady = max(pods, up) if pods < up else min(pods, down) if pods > down else pods
        if steady > pods:
            steady = min(steady, self.limit(now, pods, rule.out_limits, 1), round(rule.max))
        elif steady < pods:
            steady = max(steady, self.limit(now, pods, rule.in_limits, -1), round(rule.min))
        if steady != pods:
            self.events.append((now, steady - pods))
            self.pods = steady

    def limit(self, now: float, pods: int, limits: Sequence[Limit], sign: int) -> int:
        select = self.rule.out_select if sign > 0 else self.rule.in_select
        if select == "off":
            return pods
        if not limits:
            return pods + sign * 10**6
        found = []
        for each in limits:
            begun = pods - sum(n for at, n in self.events if at > now - each.seconds)
            if each.count:
                found.append(begun + sign * round(each.count))
            elif sign > 0:
                found.append(math.ceil(begun * (1 + each.share) - 1e-9))
            else:
                found.append(int(begun * (1 - each.share) + 1e-9))
        widest = max if (select == "most") == (sign > 0) else min
        chosen = widest(found)
        return max(chosen, pods) if sign > 0 else min(chosen, pods)


LIMITS = st.sampled_from(
    [
        (), (Limit(15, count=2),), (Limit(60, count=4), Limit(60, share=0.5)),
        (Limit(30, share=0.1),), (Limit(120, count=1), Limit(15, share=1.0)),
    ]
)  # fmt: skip


@settings(max_examples=150, deadline=None)
@given(
    st.integers(0, 10_000), LIMITS, LIMITS, st.sampled_from(["most", "least"]),
    st.sampled_from(["most", "least", "off"]), st.sampled_from([0, 30, 120, 300]),
    st.sampled_from([0, 45, 90]), st.sampled_from([None, 0.0, 0.2]),
)  # fmt: skip
def test_it_follows_the_controller_pod_by_pod(
    seed: int, out: tuple[Limit, ...], less: tuple[Limit, ...], out_select: str, in_select: str,
    window_in: float, window_out: float, tolerance_in: float | None,
) -> None:  # fmt: skip
    rule = replace(
        hpa_defaults(2, 60), metric="requests", target=10.0, delay=0.0, burst_out=None,
        out_limits=out, in_limits=less, out_select=out_select, in_select=in_select,
        window_in=window_in, window_out=window_out, tolerance_in=tolerance_in,
    )  # fmt: skip
    rule = replace(rule, also=(replace(rule, metric="queue", target=5.0),))
    rng = random.Random(seed)
    scaler, real = Scaler(rule, 1.0, 10), Controller(rule, (10.0, 5.0), 10)
    first, second = 100.0, 40.0
    for n in range(1, 120):
        if rng.random() < 0.15:
            first, second = rng.uniform(5, 500), rng.uniform(5, 250)
        now = n * 15.0
        scaler.arrive(now - 15.0, 15.0)
        real.look(now, (first, second))
        # The length of a queue is a figure of the moment and not an average.
        scaler.observe(now, 15.0, [first / scaler.ready, second / scaler.ready])
        assert scaler.wanted == real.pods, f"at {now}"


def test_pods_without_a_place_do_not_keep_the_others_from_going() -> None:
    class Full:
        def room(self, _now: float, running: float) -> float:
            return min(running, 4.0)

        def ask(self, now: float, wanted: float) -> None:
            pass

    rule = replace(hpa_defaults(2, 20), metric="requests", target=10.0, delay=0.0, window_in=60.0)
    scaler = Scaler(rule, 5.0, 4, hosts=Full())
    play(scaler, lambda now: (120 if now < 300 else 20,), 900, step=15.0)
    assert max(c.after for c in scaler.changes) == 12
    assert (scaler.ready, scaler.wanted) == (2, 2)


# By the clock ------------------------------------------------------------------------------------


def test_a_scheduled_action_sets_the_bounds_and_they_stay() -> None:
    morning = Plan(cron="0 7 * * *", min=6, max=20, count=8)
    night = Plan(cron="0 20 * * *", min=2, max=4)
    scaler = planned(RULE, morning, night)
    ready = play(scaler, lambda _: (50,), 24 * HOUR)
    assert ready[6 * 60 + 59] == 2
    assert ready[7 * 60 + 2] == 8, "two minutes to start"
    assert ready[8 * 60] == 6, "the rule takes back what is not needed, down to the minimum"
    assert ready[19 * 60 + 59] == 6
    assert ready[-1] == 2
    assert (scaler.changes[0].at, scaler.changes[0].why) == (7 * HOUR, "plan")


def test_a_lower_maximum_takes_instances_away_at_once() -> None:
    plans = (Plan(once="2026-01-05T01:00Z", max=3),)
    agenda = agenda_of(plans, replace(MONDAY, dated=True), 0.0, 2 * HOUR)
    scaler = Scaler(replace(RULE, plans=plans), 120.0, 10, agenda=agenda)
    ready = play(scaler, lambda _: (10 * 45,), 2 * HOUR)
    assert ready[59:62] == [10, 3, 3]


def test_a_profile_takes_the_place_of_the_bounds_and_gives_them_back() -> None:
    noon = Plan(cron="0 12 * * *", until="0 14 * * *", min=1, max=3)
    scaler = planned(replace(RULE, min=5, max=9), noon, start=5)
    ready = play(scaler, lambda _: (900,), 24 * HOUR)
    assert ready[11 * 60] == 9
    assert ready[13 * 60] == 3
    assert ready[16 * 60] == 9


def test_of_several_triggers_the_largest_counts_and_none_lowers_the_minimum() -> None:
    long = Plan(cron="0 8 * * *", until="0 18 * * *", min=6)
    short = Plan(cron="0 10 * * *", until="0 12 * * *", min=10)
    small = Plan(cron="0 9 * * *", until="0 19 * * *", min=1)
    scaler = planned(RULE, long, short, small)
    ready = play(scaler, lambda _: (0,), 24 * HOUR)
    at = [ready[round(hour * 60)] for hour in (7, 9, 11, 17, 23)]
    assert at == [2, 6, 10, 6, 2]


def test_the_rules_of_a_profile_count_only_while_it_holds() -> None:
    by_requests = Plan(cron="0 12 * * *", until="0 14 * * *", min=2, max=20, rules=REQUESTS)
    scaler = planned(RULE, by_requests)
    seen = []
    for n in range(24 * 60):
        scaler.arrive(n * 60.0, 60.0)
        seen.append(scaler.rules[0].metric)
        scaler.observe(n * 60.0 + 60.0, 60.0, [40.0 if seen[-1] == "cpu" else 90 / scaler.ready])
    assert [seen[hour * 60 + 1] for hour in (11, 13, 15)] == ["cpu", "requests", "cpu"]
    assert max(c.after for c in scaler.changes) == 9


def test_the_state_at_the_start_is_that_of_the_last_plan() -> None:
    evening = Plan(cron="0 20 * * *", min=12, max=12, count=12)
    assert planned(RULE, evening).ready == 12


# Pools, forecasts, zero --------------------------------------------------------------------------


def test_a_warm_pool_shortens_the_start_and_is_paid_for() -> None:
    pool = WarmPool(size=3, ready_after=30.0, paid=0.1)
    rule = replace(RULE, points_out=1, warm_pool=pool, max=8)
    scaler = Scaler(rule, ready_after=300.0, ready=2)
    assert scaler.paid == pytest.approx(2.3)
    ready = play(scaler, lambda _: (240,), 660, step=30.0)
    assert ready[2:5] == [2, 5, 5], "three of the pool serve 30 s after the reading of 60 s"
    # One new pool instance starts for each that left it, and costs its whole price meanwhile.
    assert scaler.paid == pytest.approx(scaler.wanted + 0.3)
    assert max(c.after for c in scaler.changes) >= 5


def test_a_pool_up_to_the_maximum_shrinks_as_the_group_grows() -> None:
    pool = WarmPool(size=0, ready_after=30.0, paid=0.0, prepared=6)
    scaler = Scaler(replace(RULE, points_out=1, warm_pool=pool, max=6), 300.0, 2)
    play(scaler, lambda _: (400,), 1800)
    assert (scaler.ready, scaler.paid) == (6, 6)
    launched_late = [c for c in scaler.changes if c.after > 6]
    assert not launched_late


def test_a_forecast_has_the_instances_there_before_the_load() -> None:
    def load(now: float) -> tuple[float]:
        return (600.0 if 9 <= now % 86_400 / HOUR < 17 else 80.0,)

    rule = replace(RULE, forecast=Forecast(ahead=300.0))
    scaler = Scaler(rule, ready_after=240.0, ready=2, agenda=Agenda(), repeats=86_400.0)
    ready = play(scaler, load, 2 * 86_400)
    first, second = ready[9 * 60], ready[(24 + 9) * 60]
    assert first == 2
    assert second == 12, "600% of a CPU at 50% each"
    assert ready[(24 + 8) * 60 + 54] == 2, "no sooner than needed"


@pytest.mark.parametrize(("beyond", "most"), [(0.0, 8), (0.25, 10), (math.inf, 12)])
def test_a_forecast_passes_the_maximum_only_where_it_may(beyond: float, most: float) -> None:
    rule = replace(RULE, max=8, forecast=Forecast(0.0, beyond))
    scaler = Scaler(rule, 60.0, 2, repeats=2 * HOUR)
    play(scaler, lambda now: (600.0 if now % (2 * HOUR) >= HOUR else 80.0,), 4 * HOUR)
    assert max(c.after for c in scaler.changes) == most


def test_a_group_without_work_goes_to_zero_and_comes_back() -> None:
    idle = Idle(after=300.0, wakes_at=5.0, poll=30.0)
    rule = replace(hpa_defaults(1, 10), metric="queue", target=10.0, delay=0.0, idle=idle)
    scaler = Scaler(rule, 20.0, 2)
    ready = play(scaler, lambda now: (0.0 if now < 900 else 4.0 if now < 1200 else 60.0,),
                 1800, step=15.0)  # fmt: skip
    assert ready[299 // 15] >= 1
    assert ready[330 // 15] == 0
    assert ready[1185 // 15] == 0, "four messages don't wake it: the activation is over five"
    woke = next(c for c in scaler.changes if c.why == "work")
    assert 1200 <= woke.at <= 1230
    assert ready[-1] == 6


def test_spot_instances_that_are_taken_are_replaced() -> None:
    scaler = Scaler(replace(RULE, spot=0.5), 120.0, 8)
    scaler.arrive(0.0, 60.0)
    assert scaler.interrupt(0.0, 0.5) == 2
    assert (scaler.ready, scaler.wanted) == (6, 8)
    scaler.arrive(120.0, 60.0)
    assert scaler.ready == 8


def test_an_instance_that_leaves_is_paid_for_until_its_requests_are_done() -> None:
    scaler = Scaler(replace(RULE, points_in=1), 60.0, 6, drain=300.0)
    scaler.observe(60.0, 60.0, [20.0])
    assert (scaler.ready, scaler.paid) == (3, 6)
    scaler.arrive(360.0, 60.0)
    assert scaler.paid == 3


# Always ------------------------------------------------------------------------------------------


@settings(max_examples=100, deadline=None)
@given(st.integers(0, 10_000))
def test_the_count_stays_within_the_bounds_and_whole(seed: int) -> None:
    rng = random.Random(seed)
    plans = tuple(
        Plan(cron=f"{rng.randrange(60)} {rng.randrange(24)} * * *", min=low,
             max=low + rng.randrange(9), until=rng.choice(["", f"0 {rng.randrange(24)} * * *"]))
        for low in (rng.randrange(1, 8) for _ in range(rng.randrange(4)))
    )  # fmt: skip
    pool = rng.choice([None, WarmPool(rng.randrange(4), 30.0, 0.5, reuse=rng.random() < 0.5)])
    rule = replace(RULE, also=(REQUESTS,), warm_pool=pool, plans=plans,
                   window_in=rng.choice([0.0, 300.0]))  # fmt: skip
    agenda = agenda_of(plans, MONDAY, 0.0, 86_400.0)
    scaler = Scaler(rule, rng.choice([20.0, 200.0]), 2, agenda=agenda, drain=60.0)
    for n in range(480):
        now = n * 180.0
        scaler.arrive(now, 180.0)
        load = rng.uniform(0, 1500)
        scaler.observe(now + 180.0, 180.0, [load / scaler.ready, load / 9 / scaler.ready])
        low, high = scaler.bounds
        assert low - 1e-6 <= scaler.wanted <= high + 1e-6
        assert scaler.ready == pytest.approx(round(scaler.ready))
        assert scaler.paid >= scaler.wanted >= scaler.ready > 0
