"""One scaling rule through time: when it acts, how much, and when it takes back."""

import itertools
import math
import random
import statistics
from dataclasses import replace

import pytest

from stackweight.timeline.calendar import agenda_of, clock_of
from stackweight.timeline.distribution import gamma_share
from stackweight.timeline.readers.google import mig_defaults
from stackweight.timeline.rules import Scaling, Step, hpa_defaults
from stackweight.timeline.scaler import Hosts, Scaler
from stackweight.timeline.scaling import Plan

RULE = Scaling(
    name="test",
    min=2,
    max=10,
    target=50.0,
    period=60.0,
    delay=60.0,
    points_out=3,
    points_in=5,
    scale_in_ratio=0.9,
)


def play(scaler: Scaler, demand: list[float], step: float = 60.0) -> list[float]:
    """Feed CPU demand, in instances kept fully busy; return the instances serving."""
    out = []
    for n, wanted in enumerate(demand):
        now = n * step
        scaler.arrive(now, step)
        out.append(scaler.ready)
        scaler.observe(now + step, step, min(wanted / scaler.ready, 1.0) * 100)
    return out


def test_new_instances_serve_after_three_readings_the_delay_and_the_launch() -> None:
    scaler = Scaler(RULE, ready_after=120.0, ready=2)
    ready = play(scaler, [0.8] * 5 + [1.8] * 20)
    change = scaler.changes[0]
    # Load rises at 300 s; readings end at 360, 420 and 480 and are read 60 s later.
    assert (change.at, change.before, change.after) == (540, 2, 4)
    assert ready.index(4) * 60 == 660


def test_it_never_leaves_its_bounds() -> None:
    scaler = Scaler(RULE, ready_after=60.0, ready=2)
    ready = play(scaler, [50.0] * 60 + [0.0] * 60)
    assert max(ready) == 10
    assert ready[-1] == 2


def test_removing_waits_for_every_low_reading() -> None:
    scaler = Scaler(RULE, ready_after=60.0, ready=6)
    play(scaler, [1.0] * 20)
    assert scaler.changes[0].at == 5 * 60 + 60
    assert scaler.changes[0].after == 2


def test_steps_add_more_the_further_over() -> None:
    steps = (Step(60, add=1), Step(90, add=4))
    rule = replace(RULE, target=None, steps=steps, under=20, points_out=1, delay=0.0)
    mild, hard = Scaler(rule, 60.0, 2), Scaler(rule, 60.0, 2)
    play(mild, [1.4] * 3)
    play(hard, [1.9] * 3)
    assert mild.changes[0].after == 3
    assert hard.changes[0].after == 6


def test_pods_grow_by_what_a_full_cpu_can_show() -> None:
    # A CPU cannot be more than 100% used, so with a target of 80% each reading asks for at
    # most a quarter more, however large the load is. New pods count once their own CPU is read.
    scaler = Scaler(hpa_defaults(10, 1000), ready_after=5.0, ready=10)
    ready = play(scaler, [500.0] * 15, step=15.0)
    assert all(b <= math.ceil(a * 1.25) for a, b in itertools.pairwise(ready))
    assert ready[-1] > 25


def test_pods_at_most_double_every_quarter_of_a_minute() -> None:
    # A metric that can pass its target many times over is held back by the policy.
    rule = replace(hpa_defaults(10, 1000), metric="requests", target=1.0, delay=0.0)
    scaler = Scaler(rule, ready_after=1.0, ready=10)
    for n in range(4):
        scaler.arrive(n * 15.0)
        scaler.observe((n + 1) * 15.0, 15.0, 500 / scaler.ready)
    assert [c.after for c in scaler.changes] == [20, 40, 80, 160]


def test_pods_wait_for_a_machine_with_room() -> None:
    rule = replace(RULE, points_out=1, delay=0.0)
    hosts = Hosts(per_host=2, count=1, most=3, ready_after=180.0, fewest=1)
    scaler = Scaler(rule, ready_after=10.0, ready=2, hosts=hosts)
    ready = play(scaler, [3.0] * 12)
    wanted = scaler.changes[0]
    assert wanted.after == 4
    assert ready[3] == 2, "no room on the only machine"
    assert ready[-1] == 6, "three machines hold six"
    assert hosts.paid == 3


@pytest.mark.parametrize("load", [0.9, 1.0])
def test_a_quiet_load_changes_nothing(load: float) -> None:
    scaler = Scaler(RULE, 60.0, 2)
    play(scaler, [load] * 30)
    assert scaler.changes == []


def test_readings_keep_their_period_when_steps_are_of_another_length() -> None:
    # A reading every 15 s in steps of 10 s: four a minute, each used 5 s later.
    rule = replace(RULE, period=15.0, delay=5.0, points_out=4, max=20)
    scaler = Scaler(rule, ready_after=12.0, ready=2)
    ready = play(scaler, [2.0] * 9, step=10.0)
    assert scaler.changes[0].at == 65, "the reading of 60 s"
    # They start at 77 s, closest to the step from 80 s on.
    assert ready == [2] * 8 + [4]


def test_an_instance_that_came_late_in_the_minute_worked_for_a_part_of_it() -> None:
    # Two instances were full for the minute and four joined for its last sixth.
    rule = replace(RULE, delay=0.0, points_out=1)
    scaler = Scaler(rule, ready_after=300.0, ready=2)
    for n in range(5):
        scaler.observe(n * 10 + 10.0, 10.0, 100.0)
    scaler.ready = 6
    scaler.observe(60.0, 10.0, 100.0)
    # Two times 60 s and four times 10 s out of six times 60 s are 44%, which is under the target.
    assert scaler.changes == []


def test_the_length_of_a_queue_is_read_at_that_moment() -> None:
    rule = replace(RULE, metric="queue", target=10.0, period=15.0, delay=0.0, points_out=1)
    scaler = Scaler(rule, ready_after=300.0, ready=2)
    scaler.observe(10.0, 10.0, 0.0)
    scaler.observe(20.0, 10.0, 40.0)
    # Half-way from 0 to 40 at 15 s: twice the target.
    assert [(c.at, c.metric, c.after) for c in scaler.changes] == [(15.0, 20.0, 4.0)]


def test_a_few_uneven_requests_push_a_reading_over_the_target() -> None:
    """Pods that need 48% on average, with a target of 50% and 10% to spare."""
    rule = replace(hpa_defaults(2, 20), target=50.0, delay=0.0)
    even, uneven, busy = (Scaler(rule, 10.0, 2) for _ in range(3))
    for n in range(40):
        for scaler, wobble in ((even, 0.0), (uneven, 0.12), (busy, 0.001)):
            scaler.arrive(n * 15.0, 15.0)
            # A second's use varies by this much; over 15 s it is 9% for the uneven ones.
            scaler.observe(n * 15.0 + 15.0, 15.0, 96.0 / scaler.ready, wobble)
    assert (even.ready, busy.ready) == (2, 2)
    assert uneven.ready == 3, "one of twenty readings is over 55% more often than not"
    assert len(uneven.changes) == 1, "and it stays, because the highest of five minutes counts"


def test_chance_does_not_hide_a_load_that_is_gone() -> None:
    rule = replace(hpa_defaults(2, 20), target=50.0, delay=0.0)
    scaler = Scaler(rule, 10.0, 10)
    for n in range(40):
        scaler.arrive(n * 15.0, 15.0)
        scaler.observe(n * 15.0 + 15.0, 15.0, 100.0 / scaler.ready, 0.12)
    assert scaler.ready == 3


def test_half_as_many_more_goes_by_the_machines_it_knows() -> None:
    """Three full machines on Google Cloud get two more, and no others while those two start."""
    rule = replace(mig_defaults(3, 40), target=50.0, delay=0.0)
    scaler = Scaler(rule, 150.0, 3)
    for n in range(8):
        scaler.arrive(n * 60.0, 60.0)
        scaler.observe(n * 60.0 + 60.0, 60.0, 100.0)
    assert [(c.at, c.after) for c in scaler.changes] == [(60.0, 5), (240.0, 8), (420.0, 12)]


def test_a_group_that_is_not_full_gets_all_it_needs() -> None:
    scaler = Scaler(replace(mig_defaults(3, 40), target=45.0), 60.0, 3)
    scaler.observe(60.0, 60.0, 90.0)
    assert scaler.wanted == 3  # nobody has the minute's figure yet
    scaler.observe(120.0, 60.0, 90.0)
    assert [(c.at, c.after) for c in scaler.changes] == [(90.0, 6)]


def test_a_simple_policy_waits_from_the_moment_its_instances_serve() -> None:
    """Two more each time, 100 s to start and a minute's cooldown, whatever the warm-up."""
    rule = replace(RULE, target=None, steps=(Step(50, add=2),), delay=0.0, points_out=1,
                   cooldown_out=60.0, warm_up=600.0, simple=True)  # fmt: skip
    scaler = Scaler(rule, 100.0, 2)
    for n in range(8):
        scaler.arrive(n * 60.0, 60.0)
        scaler.observe(n * 60.0 + 60.0, 60.0, 100.0)
    assert [(c.at, c.after) for c in scaler.changes] == [(60.0, 4), (240.0, 6), (420.0, 8)]


def _removes_at(varies: float) -> float:
    """Return when ten instances at 34% of a target of 40% become fewer."""
    rule = replace(RULE, target=40.0, delay=0.0, points_in=15, warm_up=0.0, cooldown_in=0.0)
    scaler = Scaler(rule, 60.0, 10)
    for n in range(600):
        scaler.observe(n * 60.0 + 60.0, 60.0, 34.0 * 10 / scaler.ready, varies)
        if scaler.changes:
            return scaler.changes[0].at / 60
    return math.inf


def test_fifteen_low_readings_in_a_row_take_longer_when_they_vary() -> None:
    """Each is under the limit of 36% with a chance ``p``: a run of 15 takes ``n`` of them."""
    varies = 0.3  # 7% from one minute to the next
    p = gamma_share(1.0, varies / 60, 36 / 34)
    dice = random.Random(1)

    def until() -> int:
        n = run = 0
        while run < 15:
            n, run = n + 1, run + 1 if dice.random() < p else 0
        return n

    half = statistics.median(until() for _ in range(4000))
    assert _removes_at(0.0) == 15
    assert _removes_at(varies) == pytest.approx(half, rel=0.05)
    assert half > 25


def test_the_highest_of_a_window_holds_a_group_up_only_where_there_is_one() -> None:
    """Three at 23% of a target of 40% do with two, though a third would come back by chance."""
    rule = replace(RULE, target=40.0, delay=0.0, points_in=15, warm_up=0.0, cooldown_in=0.0)
    scaler = Scaler(rule, 60.0, 3)
    for n in range(40):
        scaler.observe(n * 60.0 + 60.0, 60.0, 23.0 * 3 / scaler.ready, 1.5)
    assert scaler.wanted == 2


def test_what_a_plan_added_before_the_start_stays_when_the_next_lowers_the_minimum() -> None:
    """At least 229 from 21:00, at least 87 from 00:15, and no rule that would remove any."""
    evening = Plan(cron="0 21 * * *", min=229, max=369)
    night = Plan(cron="15 0 * * *", min=87, max=369)
    rule = Scaling("scheduled", 94, 369, plans=(evening, night))
    clock = clock_of("06:00", "UTC")
    scaler = Scaler(rule, 60, 165, agenda=agenda_of(rule.plans, clock, 0, 3600))
    assert scaler.ready == 229
