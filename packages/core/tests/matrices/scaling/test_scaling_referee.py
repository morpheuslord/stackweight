"""The simulators of matrix 6 against arithmetic and against what the platforms publish."""

from __future__ import annotations

import statistics
from collections import Counter
from itertools import pairwise

import pytest
from support.autoscalers import (
    AwsGroup,
    AzureAutoscale,
    AzureProfile,
    AzureRule,
    Behaviour,
    GoogleGroup,
    Keda,
    NodeAutoscaler,
    PodAutoscaler,
    PodMetric,
    Tracking,
    Window,
)
from support.fleet import Balancer, Fleet
from support.shape_simulator import Counted, World


def _play(fleet: Fleet, rate: float, seconds: float, begins: float = 0.0) -> Counted:
    counted = Counted(begun=0.0)
    fleet.world.arrivals(lambda t: rate if t >= begins else 0.001, rate, seconds,
                         lambda: fleet.world.start(fleet.request(counted)))  # fmt: skip
    fleet.world.run(seconds)
    return counted


def _fleet(seed: int = 1, **given: object) -> Fleet:
    usual: dict[str, object] = {"count": 1, "cores": 1, "work": 0.1, "waiting": 10_000}
    return Fleet(World(seed), **{**usual, **given})  # type: ignore[arg-type]


def _steps(fleet: Fleet) -> list[int]:
    return [int(n) for _, n in fleet.served.counts]


# -- balancers -----------------------------------------------------------------------------------


def test_one_shared_cpu_is_the_textbook_queue() -> None:
    """Random arrivals on one shared CPU: ``work / (1 - use)``, whatever the work's spread."""
    means = [_play(_fleet(n), 6, 5000).mean for n in range(4)]
    assert statistics.fmean(means) == pytest.approx(0.1 / 0.4, rel=0.05)


def test_better_choices_make_shorter_queues() -> None:
    """At 85%: at random is the slowest, taking turns is better, fewest requests is best."""
    found = {
        how: statistics.fmean(
            _play(_fleet(n, count=4, balancer=Balancer(how)), 34, 2000).mean for n in range(2)
        )
        for how in ("random", "round_robin", "two_choices", "least_requests")
    }
    assert found["random"] == pytest.approx(0.1 / 0.15, rel=0.10)
    ranked = sorted(found, key=lambda how: found[how])
    assert ranked == ["least_requests", "two_choices", "round_robin", "random"]


def test_taking_turns_gives_each_as_much() -> None:
    fleet = _fleet(count=3, balancer=Balancer("round_robin"))
    _play(fleet, 20, 200)
    taken = [m.taken for m in fleet.machines]
    assert max(taken) - min(taken) <= 1


def test_a_zone_keeps_its_half() -> None:
    fleet = _fleet(count=3, zones=("a", "b"), places=("a", "a", "b"),
                   balancer=Balancer(cross_zone=False))  # fmt: skip
    _play(fleet, 15, 2000)
    shares = Counter({m.zone: 0 for m in fleet.machines})
    for m in fleet.machines:
        shares[m.zone] += m.taken
    assert shares["b"] / shares.total() == pytest.approx(0.5, abs=0.02)


def test_a_new_instance_warms_up() -> None:
    """Over a slow start its share grows evenly, so it gets half of what the other one gets."""
    fleet = _fleet(balancer=Balancer("round_robin", slow_start=300), count=1)
    fleet.launch(1)
    _play(fleet, 5, 300)
    old, new = (m.taken for m in fleet.machines)
    # With weights 1 and w its share is w / (1 + w); w from 0 to 1 gives 1 - ln 2 on average.
    assert new / (old + new) == pytest.approx(0.307, abs=0.03)


def test_a_dead_instance_fails_its_share_until_the_checks_say_so() -> None:
    lost = []
    for n in range(12):
        fleet = _fleet(n, count=4, balancer=Balancer(checks_every=10, fails_after=3))
        fleet.world.at(100.0, lambda f=fleet: f.lose(f.known[:1]))
        lost.append(_play(fleet, 20, 200).failed)
    assert statistics.fmean(lost) == pytest.approx(20 / 4 * 25, rel=0.15)


# -- autoscalers ---------------------------------------------------------------------------------


def _hpa(asked: dict[float, float], seconds: float, count: int = 1, **more: object) -> Fleet:
    fleet = _fleet(count=count)

    def value() -> float:
        return next(v for t, v in reversed(asked.items()) if t <= fleet.world.now)

    metric = PodMetric("queue", 1.0, outside=value)
    usual: dict[str, object] = {"least": 1, "most": 100}
    PodAutoscaler(fleet, metrics=(metric,), **{**usual, **more}).begin()  # type: ignore[arg-type]
    fleet.world.run(seconds)
    return fleet


def test_pods_double_or_grow_by_four_every_15_seconds() -> None:
    """The documented default: the larger of 100% and 4 pods in 15 seconds."""
    grown = _hpa({0: 1, 20: 80}, 100)
    ends = [n for (t, n), (u, _) in pairwise(grown.served.counts) if u > t]
    assert [int(n) for n in ends] == [1, 5, 10, 20, 40]
    assert grown.desired == 80


def test_pods_go_five_minutes_after_the_last_high_wish() -> None:
    fleet = _hpa({0: 10, 100: 2}, 1000, count=10)
    gone = fleet.served.counts[1][0]
    assert 100 + 285 <= gone <= 100 + 315
    assert fleet.desired == 2


def test_a_policy_of_one_pod_a_minute() -> None:
    down = Behaviour((("Pods", 1, 60),), 0.0)
    fleet = _hpa({0: 5, 100: 1}, 1000, count=5, down=down)
    times = [t for t, _ in fleet.served.counts[1:]]
    assert _steps(fleet) == [5, 4, 3, 2, 1]
    assert all(60 <= b - a <= 75 for a, b in pairwise(times))


def test_ten_percent_off_changes_nothing() -> None:
    assert _steps(_hpa({0: 10.9}, 300, count=10)) == [10]
    assert _hpa({0: 11.2}, 300, count=10).desired == 12


def test_keda_starts_one_and_takes_the_last_after_its_cooldown() -> None:
    fleet = _fleet(count=0)
    asked = {0: 0.0, 100: 1.0, 200: 0.0}

    def value() -> float:
        return next(v for t, v in reversed(asked.items()) if t <= fleet.world.now)

    hpa = PodAutoscaler(fleet, 1, 5, (PodMetric("queue", 1.0, outside=value),))
    Keda(hpa, 0, lambda: value() > 0).begin()
    fleet.world.run(1000)
    (_, none), (up, one), (gone, last) = fleet.served.counts
    assert (none, one, last) == (0, 1, 0)
    assert 100 <= up <= 130
    assert 170 + 300 <= gone <= 200 + 300 + 30


def test_a_jump_reaches_a_service_when_aws_says_it_does() -> None:
    """AWS measured 363 s from a load step to the scale-out at one-minute metrics."""
    begun = []
    for n in range(12):
        fleet = _fleet(n, count=2, waiting=20)
        AwsGroup(fleet, 2, 4, (Tracking("cpu", 50),)).begin()
        _play(fleet, 40, 700, begins=100.0)
        begun.append(fleet.served.counts[1][0] - 100)
    # Its figure has the whole minute in progress; a step early in a minute already counts for it.
    assert 363 - 120 <= min(begun) <= max(begun) <= 363


def test_a_schedule_sets_its_count_on_time() -> None:
    fleet = _fleet(count=2)
    windows = (Window(600.0, least=6, most=8, count=6), Window(1200.0, least=2, most=8, count=2))
    AwsGroup(fleet, 2, 8, (), windows=windows).begin()
    fleet.world.run(1500)
    assert [(t, n) for t, n in fleet.served.counts if t in (0, 1200) or n == 6] == [
        (0.0, 2), (600.0, 6), (1200.0, 2)]  # fmt: skip


def test_azure_does_not_remove_what_it_would_add_again() -> None:
    """The example of the documentation: two rules so close that removing one would add it back."""

    def after(threshold: float) -> int:
        rules = (AzureRule("cpu", True, 70, 1), AzureRule("cpu", False, threshold, 1))
        fleet = _fleet(count=3)
        AzureAutoscale(fleet, (AzureProfile(2, 5, 3, rules),)).begin()
        _play(fleet, 15.5, 3000)  # 52% of three, 78% of two
        return fleet.desired

    assert after(60) == 3


def test_google_adds_half_at_most_when_the_cpus_are_full() -> None:
    fleet = _fleet(count=4, waiting=20)
    GoogleGroup(fleet, 4, 20, 0.4).begin()
    _play(fleet, 400, 200)
    assert _steps(fleet)[-1] >= 6
    assert [n for n in _steps(fleet) if n > 4][:2] == [5, 6]
    second = [t for t, n in fleet.served.counts if n > 6]
    assert not second or second[0] - fleet.served.counts[1][0] >= 59


def test_nodes_come_for_waiting_pods_and_go_after_ten_minutes() -> None:
    fleet = _fleet(count=2)
    nodes = NodeAutoscaler(fleet, 1, 3, 1, 4, 100.0)
    nodes.begin()
    fleet.world.at(50.0, lambda: fleet.launch(6))
    fleet.world.at(500.0, lambda: fleet.remove(6))
    fleet.world.run(2000)
    (_, one), (up, _), (_, three), (down, last) = nodes.counts
    assert (one, three, last) == (1, 3, 1)
    assert 150 <= up <= 160
    assert 1100 <= down <= 1150
    assert nodes.finish() == pytest.approx(2000 + 2 * (down - up + 100), rel=0.01)
