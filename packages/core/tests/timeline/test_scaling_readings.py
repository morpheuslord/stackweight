"""What a rule makes of its readings: which instances they are of, and what is paid meanwhile."""

from __future__ import annotations

import itertools
import random
from dataclasses import replace
from statistics import fmean

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stackweight.timeline.billed import Bill
from stackweight.timeline.distribution import gamma_share
from stackweight.timeline.rules import hpa_defaults
from stackweight.timeline.scaler import Scaler
from stackweight.timeline.scaling import Scaling, Step, StepIn
from stackweight.timeline.tracker import Standing, Tracker

HPA = replace(hpa_defaults(2, 20), target=50.0, delay=0.0)
AZURE = Scaling(
    name="azure", min=2, max=10, steps=(Step(60, add=1),), in_steps=(StepIn(50, remove=1),),
    under=50, period=60, cooldown_out=300, cooldown_in=300, cooldown_all=True,
    average_out=300, average_in=300, steady=True,
)  # fmt: skip


def read(tracker: Tracker, value: float, counted: float, group: Standing) -> None:
    """Take one reading of ``counted`` instances and use it when the group is as given."""
    period = tracker.rule.period
    tracker.take(period, period, value, 0.0, counted)
    tracker.read(group)


def test_a_load_that_climbs_faster_adds_no_later() -> None:
    """Around its limit an average of five minutes goes up and down; every reading still ends."""
    adds = []
    for top in range(70, 100, 5):
        scaler = Scaler(AZURE, 60.0, 2, phase=0.5)
        for now in range(3600):
            scaler.arrive(now, 1.0)
            scaler.observe(now + 1.0, 1.0, 55 + (top - 55) * min(now / 1200, 1.0))
        adds.append(scaler.changes[0].at)
    assert adds == sorted(adds, reverse=True)


# Whose figures they are --------------------------------------------------------------------------


def test_a_reading_is_of_the_pods_that_were_there() -> None:
    """Two full pods at four times the target ask for eight, though four serve by now."""
    tracker = Tracker(HPA)
    read(tracker, 200.0, 2, Standing(counted=4, ready=4, wanted=4))
    assert tracker.wish == 8


def test_pods_that_join_late_in_a_reading_do_not_multiply_it() -> None:
    """24 requests a second need eight pods at three each, also while four become eight."""
    rule = replace(HPA, metric="requests", target=3.0)
    for joined in (7.0, 9.0, 11.0, 13.0, 15.0):
        tracker = Tracker(rule)
        tracker.take(joined, joined, 6.0, 0.0, 4)
        tracker.take(joined + 10.0, 10.0, 3.0, 0.0, 8)
        tracker.read(Standing(counted=8, ready=8, wanted=8))
        assert tracker.wish <= 8


def test_pods_that_start_hold_back_a_small_step_up() -> None:
    """As in GetResourceReplicas: four at 54% and four at nothing are under the target."""
    tracker = Tracker(HPA)
    read(tracker, 104.0, 4, Standing(counted=4, ready=4, wanted=8))
    assert tracker.wish == 8  # 8.32 pods: within 10% of the eight there will be
    read(tracker, 120.0, 4, Standing(counted=4, ready=4, wanted=8))
    assert tracker.wish == 10


def test_a_new_pod_counts_after_one_window_of_its_cpu() -> None:
    """Asked for after 15 s and ready after 35, two pods fill the window from 45 s to 60 s."""
    scaler = Scaler(HPA, ready_after=20.0, ready=2)
    for n in range(20):
        scaler.arrive(n * 5.0, 5.0)
        scaler.observe(n * 5.0 + 5.0, 5.0, 100.0)
    assert [(c.at, c.after) for c in scaler.changes] == [(15.0, 4), (60.0, 8)]


def test_a_window_holds_what_was_asked_since_it_began() -> None:
    """At 45 s, the last 30 s hold what was asked at 30 s and 45 s, and no longer at 15 s."""
    scaler = Scaler(replace(HPA, window_out=30.0), ready_after=0.0, ready=2)
    for n in range(6):
        scaler.observe(n * 15.0 + 15.0, 15.0, 50.0 if n == 0 else 100.0)
    assert (scaler.changes[0].at, scaler.changes[0].after) == (45.0, 4)


def test_a_step_adds_to_the_instances_whose_warm_up_is_over() -> None:
    """The four that warm up are a part of what the same breach asks for again."""
    rule = Scaling(name="step", min=2, max=20, steps=(Step(60, add=4),), warm_up=300)
    scaler = Scaler(rule, ready_after=60.0, ready=2)
    for n in range(5):
        scaler.arrive(n * 60.0, 60.0)
        scaler.observe(n * 60.0 + 60, 60.0, 90.0)
    assert scaler.wanted == 6


# Azure -------------------------------------------------------------------------------------------


def test_a_window_is_averaged_and_not_counted() -> None:
    """Two minutes at 100% after three at 40% are 64% on average, which is over 60%."""
    scaler = Scaler(AZURE, ready_after=60.0, ready=2)
    for n, value in enumerate([55, 55, 55, 55, 40, 40, 40, 100, 100]):
        assert not scaler.changes, n
        scaler.arrive(n * 60.0, 60.0)
        scaler.observe(n * 60.0 + 60, 60.0, value)
    assert [(c.after, c.metric) for c in scaler.changes] == [(3, 64)]


def test_none_is_removed_that_would_come_back() -> None:
    """Three at 47% would be two at 70%, over the 60% at which one is added."""
    scaler = Scaler(AZURE, ready_after=60.0, ready=3)
    for n in range(30):
        scaler.observe(n * 60.0 + 60, 60.0, 47.0)
    assert scaler.wanted == 3
    for n in range(30, 60):
        scaler.observe(n * 60.0 + 60, 60.0, 39.0)
    assert scaler.wanted == 2


# What is paid ------------------------------------------------------------------------------------


def test_an_instance_is_paid_for_until_the_moment_it_goes() -> None:
    scaler = Scaler(replace(HPA, window_in=0.0, tolerance=0.1), 0.0, 4, drain=30.0)
    scaler.arrive(0.0, 60.0)
    scaler.bill(0.0)
    scaler.observe(60.0, 60.0, 25.0)  # the first look is after 15 s, and two are enough
    assert scaler.wanted == 2
    assert scaler.bill(60.0) == (4, pytest.approx(2 * 60 + 2 * (15 + 30)))
    assert scaler.bill(120.0) == (2, pytest.approx(2 * 60))


@settings(max_examples=100, deadline=None)
@given(
    demand=st.lists(st.floats(0, 12), min_size=10, max_size=60),
    step=st.sampled_from([10.0, 60.0, 600.0]),
    drain=st.sampled_from([0.0, 45.0, 300.0]),
)
def test_what_serves_is_paid_for(demand: list[float], step: float, drain: float) -> None:
    scaler = Scaler(HPA, 20.0, 2, drain=drain)
    scaler.bill(0.0)
    for n, wanted in enumerate(demand):
        now = n * step
        scaler.arrive(now, step)
        serving = scaler.ready
        scaler.observe(now + step, step, min(wanted / serving, 2.0) * 100)
        most, seconds = scaler.bill(now + step)
        assert serving <= most
        assert 0 < seconds <= most * step + 1e-6


def test_a_bill_adds_up_whatever_the_steps() -> None:
    short, long = Bill(), Bill()
    for bill, times in ((short, (0, 5, 10, 25, 40, 60)), (long, (0, 10, 40, 60))):
        for now in times:
            bill.pay(now, 3 if now <= 10 else 5 if now <= 40 else 2)
    assert short.take(2) == long.take(2) == (5, 3 * 10 + 5 * 30 + 2 * 20)


# By chance ---------------------------------------------------------------------------------------


def by_chance(uneven: float, value: float, readings: int = 400) -> list[int]:
    """Return which of the readings of a steady metric is taken to be over its target."""
    tracker, group, found = Tracker(HPA), Standing(counted=4, ready=4, wanted=4), []
    for n in range(readings):
        tracker.take(15.0 * (n + 1), 15.0, value, uneven, 4)
        tracker.read(group)
        if tracker.by_chance:
            found.append(n)
            assert tracker.wish == 5
    return found


def test_a_reading_by_chance_comes_as_often_as_it_is_due() -> None:
    """At 80% of the target, a count of 36 requests a reading is over 110% once in 56 readings."""
    found = by_chance(15 / 36, 40.0)
    due = 1 / (1 - gamma_share(1.0, 1 / 36, 1.1 / 0.8))
    assert due == pytest.approx(56, abs=5)
    assert all(b - a == pytest.approx(due, abs=1.5) for a, b in itertools.pairwise([-1, *found]))
    assert by_chance(15 / 36, 20.0) == []


@pytest.mark.parametrize(
    ("value", "varies", "window", "points"),
    [(45.0, 0.1, 1, 1), (47.0, 0.1, 1, 3), (46.0, 0.1, 5, 1), (45.0, 0.15, 10, 1)],
    ids=["one reading", "three in a row", "five minutes", "ten minutes"],
)
def test_a_reading_by_chance_comes_as_often_as_in_random_minutes(
    value: float, varies: float, window: int, points: int
) -> None:
    """An average that moves is over its limit more often than one of windows side by side."""
    rule = replace(AZURE, steps=(Step(50, add=1),), points_out=points,
                   average_out=60.0 * window if window > 1 else 0.0)  # fmt: skip
    tracker, group, found = Tracker(rule), Standing(counted=4, ready=4, wanted=4), []
    for n in range(4000):
        tracker.take(60.0 * (n + 1), 60.0, value, varies**2 * 60, 4)
        tracker.read(group)
        if tracker.by_chance:
            found.append(n)
    dice, shape, real = random.Random(1), 1 / varies**2, []
    for _ in range(1000):
        minutes, row, n = [dice.gammavariate(shape, value / shape) for _ in range(window)], 0, 0
        while row < points:
            minutes = [*minutes[1:], dice.gammavariate(shape, value / shape)]
            row, n = row + 1 if fmean(minutes) > 50 else 0, n + 1
        real.append(n)
    usual = fmean(b - a for a, b in itertools.pairwise(found))
    assert usual == pytest.approx(fmean(real), rel=0.25)


def test_luck_decides_when_a_reading_is_high_by_chance() -> None:
    """One of ten times it comes before a tenth of the usual time, and as often after 2.3 of it."""
    first = {}
    for luck in (-1.0, 0.0, 1.0):
        tracker, group = Tracker(HPA, luck=luck), Standing(counted=4, ready=4, wanted=4)
        for n in range(400):
            tracker.take(15.0 * (n + 1), 15.0, 40.0, 15 / 36, 4)
            tracker.read(group)
            if tracker.by_chance:
                first[luck] = n + 1
                break
    assert first[-1.0] == pytest.approx(0.105 * first[0.0], abs=1)
    assert first[1.0] == pytest.approx(2.303 * first[0.0], abs=2)


@settings(max_examples=60)
@given(uneven=st.floats(0.01, 2.0), value=st.floats(5.0, 54.0))
def test_more_chance_never_waits_longer(uneven: float, value: float) -> None:
    calm, wild = by_chance(uneven, value, 200), by_chance(uneven * 1.5, value, 200)
    assert len(wild) >= len(calm)


def test_a_limit_is_passed_at_any_moment_of_a_period() -> None:
    """An alarm that nobody lined up with the load goes off after the same time on average.

    From 20% to 100% it takes half a minute of the load until the average is over 60%. So the first
    minute goes off when it has more than that, and otherwise the next one: after 45 s or 75 s.
    """
    rule = replace(AZURE, average_out=0.0, average_in=0.0)
    for quiet in (300, 320, 340, 355):
        tracker, now = Tracker(rule, phase=0.5), 0.0
        while now < quiet:
            now += 5.0
            tracker.take(now, 5.0, 20.0, 0.0, 2)
            while tracker.due <= now:
                tracker.read(Standing(counted=2, ready=2, wanted=2))
        while tracker.due > now:
            now += 5.0
            tracker.take(now, 5.0, 100.0, 0.0, 2)
        while tracker.due <= now:
            tracker.read(Standing(counted=2, ready=2, wanted=2))
        assert now - quiet == 60
        assert tracker.value == pytest.approx(100)


def test_the_length_of_a_queue_is_read_and_not_averaged() -> None:
    """It is over its limit from the moment it passes it, half a minute before the next reading."""
    rule = Scaling(name="workers", min=2, max=9, metric="queue", target=20.0, period=60)
    for quiet in (300, 320, 340, 355):
        tracker, now = Tracker(rule, phase=0.5), 0.0
        while now < quiet + 60:
            now += 5.0
            tracker.take(now, 5.0, 0.0 if now <= quiet else 2.0 * (now - quiet), 0.0, 2)
            while tracker.due <= now:
                due = tracker.due
                tracker.read(Standing(counted=2, ready=2, wanted=2))
                if tracker.over:
                    assert due - quiet == pytest.approx(10 + 30, abs=5)
                    break
            if tracker.over:
                break
        assert tracker.over, "it reads the queue within a minute"


def test_an_alarm_that_stays_on_acts_each_minute_after_its_cooldown() -> None:
    """Three high minutes are needed once, not again for every step (an ECS service)."""
    rule = Scaling(
        "ecs", 2, 20, target=60.0, period=60, points_out=3, cooldown_out=60, cooldown_in=300,
        points_in=15,
    )  # fmt: skip
    scaler = Scaler(rule, ready_after=600.0, ready=2)
    for n in range(8):
        scaler.arrive(n * 60.0, 60.0)
        scaler.observe((n + 1) * 60.0, 60.0, 100.0)
    assert [c.at for c in scaler.changes][:3] == [180.0, 240.0, 300.0]


def test_a_larger_breach_adds_the_rest_within_a_cooldown() -> None:
    """The example of Application Auto Scaling's page: a step of 3 after one of 2 adds 1."""
    steps = (Step(60, add=2), Step(80, add=3))
    rule = Scaling(
        "ecs", 2, 20, steps=steps, period=60, points_out=1, points_in=99, cooldown_out=300,
        last_counts=True,
    )  # fmt: skip
    scaler = Scaler(rule, ready_after=30.0, ready=4)
    for n, value in enumerate((70.0, 70.0, 90.0, 90.0, 90.0, 90.0, 90.0)):
        scaler.arrive(n * 60.0, 60.0)
        scaler.observe((n + 1) * 60.0, 60.0, value)
    # What was added at 60 s stops counting at 360 s, and the step of 3 adds the 2 again.
    assert [(c.at, c.after) for c in scaler.changes] == [(60, 6), (180, 7), (360, 9)]


def test_a_service_takes_one_change_at_a_time() -> None:
    rule = Scaling("endpoint", 1, 20, target=50.0, period=60, points_out=1, one_at_a_time=True)
    scaler = Scaler(rule, ready_after=170.0, ready=2)
    for n in range(4):
        scaler.arrive(n * 60.0, 60.0)
        scaler.observe((n + 1) * 60.0, 60.0, 100.0)
    assert [c.at for c in scaler.changes][:2] == [60, 240]


def test_an_alarm_counts_who_joined_within_a_step() -> None:
    """Two that join 20 s into a long step serve when its next reading is used, not one step on."""
    rule = Scaling("alarm", 2, 20, target=50.0, period=60, points_out=1, points_in=99)
    scaler = Scaler(rule, ready_after=20.0, ready=2)
    scaler.observe(60.0, 60.0, 100.0)
    scaler.arrive(60.0, 60.0)
    scaler.observe(120.0, 60.0, 100.0)
    assert [(c.at, c.after) for c in scaler.changes] == [(60.0, 4), (120.0, 8)]


def test_a_minute_with_more_instances_in_it_removes_no_others() -> None:
    """Thirteen at 35% became seven, which have 65% to do: AWS goes no further at 70%."""
    rule = Scaling(name="ecs", min=2, max=14, target=70, period=60, points_in=1, scale_in_ratio=0.9)
    tracker = Tracker(rule)
    tracker.take(12.0, 12.0, 35.0, 0.0, 13)
    tracker.take(60.0, 48.0, 65.0, 0.0, 7)
    tracker.read(Standing(counted=7, ready=7, wanted=7))
    assert tracker.wish == 7


def test_a_long_step_does_not_end_a_warm_up_early() -> None:
    """Two that serve from 110 s and are warm at 155 s don't count at 120 s, within a step."""
    rule = Scaling(name="asg", min=2, max=40, target=50, period=60, warm_up=45, in_service=True)
    scaler = Scaler(rule, ready_after=50.0, ready=2)
    for begins, ends in ((0.0, 60.0), (60.0, 115.0), (115.0, 215.0)):
        scaler.arrive(begins, ends - begins)
        scaler.observe(ends, ends - begins, 100.0)
    assert [(c.at, c.after) for c in scaler.changes] == [(60.0, 4), (180.0, 8)]
