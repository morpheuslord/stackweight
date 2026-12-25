"""One scaling rule through time: when it acts, how much, and when it takes back."""

import itertools
import math
from dataclasses import replace

import pytest

from stackweight.timeline.rules import Scaling, Step, hpa_defaults
from stackweight.timeline.scaler import Hosts, Scaler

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
        scaler.arrive(now)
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
    # most a quarter more, however large the load is.
    scaler = Scaler(hpa_defaults(10, 1000), ready_after=5.0, ready=10)
    ready = play(scaler, [500.0] * 12, step=15.0)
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
