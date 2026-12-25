"""The load model against a simulator that plays every request.

Each system is described once and given to both: :mod:`support.request_simulator` counts what
happens to single requests, the load model computes it. The two share no code. The tolerances
here are the ones the accuracy page states.
"""

from __future__ import annotations

import random
import statistics

import pytest
from support.modelled import model_of
from support.request_simulator import (
    Autoscaler,
    Bucket,
    Machines,
    Pause,
    Report,
    System,
    Work,
    play,
)

from stackweight.timeline.profiles import Curve
from stackweight.timeline.simulate import Run, simulate
from stackweight.timeline.steady import steady_latency, steady_state


def random_system(seed: int, requests: int, busiest: float) -> tuple[System, float]:
    """Draw a system: one or two groups, workers or not, shared or in order, two kinds."""
    rng = random.Random(seed)
    spread = rng.choice([0.5, 1.0, 1.0, 1.5])
    machines, servers = rng.randint(1, 3), rng.choice([1, 2, 4])
    groups = {"a": Machines(machines, servers, shared=rng.random() < 0.5)}
    if behind := rng.random() < 0.6:
        groups["d"] = Machines(1, rng.choice([1, 2, 4]), shared=rng.random() < 0.5)
    size = rng.uniform(0.002, 0.02)
    route: list[tuple[float, list[Work | Pause]]] = []
    for share in [1.0] if rng.random() < 0.5 else [0.7, 0.3]:
        mean = size * rng.uniform(0.4, 2)
        steps: list[Work | Pause] = [Work("a", mean, spread)]
        if rng.random() < 0.6:
            steps.append(Pause(mean * rng.uniform(1, 4)))
        if behind:
            part = groups["d"].servers / (machines * servers) * 2
            steps.append(Work("d", mean * rng.uniform(0.1, 0.6) * part, 1.0))
        route.append((share, steps))
    each = {
        name: sum(
            share * s.mean
            for share, steps in route
            for s in steps
            if isinstance(s, Work) and s.group == name
        )
        / (group.count * group.servers)
        for name, group in groups.items()
    }
    rate = busiest / max(each.values())
    front = None
    if rng.random() < 0.4:
        held = rate * sum(share * s.mean for share, steps in route for s in steps) / machines
        groups["a"].workers = max(servers + 1, int(held * rng.uniform(1.6, 4)) + 1)
        front = "a"
    until = requests / rate
    return System(groups, route, lambda _: rate, rate, until, until / 20, front, seed=seed), rate


def errors_of(seed: int, requests: int, busiest: float) -> list[tuple[float, float, float]]:
    """Return how far the model's average, median and 95th percentile are off, per kind."""
    system, rate = random_system(seed, requests, busiest)
    report = play(system)
    model = model_of(system, rate)
    found = steady_latency(model, [a.rate for a in model.actions], "average")
    out = []
    for kind, entry in enumerate(found):
        assert entry.mean_ms is not None
        assert entry.p50_ms is not None
        assert entry.p95_ms is not None
        times = [t for t, k in zip(report.times, report.kinds, strict=True) if k == kind]
        counted = (statistics.mean(times), report.quantile(0.5, kind), report.quantile(0.95, kind))
        out.append(
            (
                entry.mean_ms / counted[0] / 1000 - 1,
                entry.p50_ms / counted[1] / 1000 - 1,
                entry.p95_ms / counted[2] / 1000 - 1,
            )
        )
    return out


def check(errors: list[tuple[float, float, float]], median: float, worst: float) -> None:
    for column in range(3):
        sizes = sorted(abs(e[column]) for e in errors)
        assert statistics.median(sizes) <= median
        assert sizes[-1] <= worst


def test_random_systems_answer_as_fast_as_played() -> None:
    found = [
        e
        for seed in range(100, 114)
        for e in errors_of(seed, 12_000, random.Random(seed).uniform(0.2, 0.75))
    ]
    check(found, median=0.05, worst=0.30)


@pytest.mark.agreement
def test_many_random_systems() -> None:
    found = [
        e
        for seed in range(200, 280)
        for e in errors_of(seed, 40_000, random.Random(seed).uniform(0.2, 0.8))
    ]
    check(found, median=0.03, worst=0.25)


def test_utilisation_is_what_the_servers_were_busy() -> None:
    system, rate = random_system(7, 20_000, 0.6)
    report = play(system)
    model = model_of(system, rate)
    use = steady_state(model, [a.rate for a in model.actions]).system.use
    for s, station in enumerate(model.stations):
        if station.dimension == "cpu_ms_per_s":
            name = model.pools[station.pool].label.removeprefix("aws_instance.").partition("[")[0]
            group = system.groups[name]
            counted = report.busy[name] / (group.count * group.servers * report.seconds)
            assert use[s] == pytest.approx(counted, rel=0.05)


def both(system: System, base: float, step: float = 10.0, **settings: object) -> tuple[Report, Run]:
    """Play a system whose rate changes, and simulate the same with the model."""
    clients = settings.pop("clients", None)
    runtime = settings.pop("runtime", None)
    model = model_of(system, base, clients=clients, runtime=runtime)  # type: ignore[arg-type]
    count = round(system.until / step)
    values = [system.rate((n + 0.5) * step) / base for n in range(count)]
    return play(system), simulate(model, Curve(step, values, False))


def growing(t: float) -> float:
    """Return a load that passes the 100 a second of two machines after 1,200 seconds."""
    return 50.0 * (1 + 3 * t / 3600)


def total(rates: list[float], step: float) -> float:
    return sum(rates) * step


def test_a_group_breaks_at_the_same_load() -> None:
    """With a short queue, what does not fit is refused at once."""
    system = System(
        {"a": Machines(2, 1, most_waiting=50)},
        [(1.0, [Work("a", 0.02)])],
        growing,
        200,
        3600,
        seed=3,
    )
    report, run = both(system, 50.0, runtime={"a": {"queue_limit": 50}})
    full = next(t for t, use in zip(run.times, run.series.use[0], strict=True) if use >= 1)
    assert full == pytest.approx(1200, abs=30)
    assert total(run.series.served[0], run.step_s) == pytest.approx(len(report.times), rel=0.02)
    failed = [o * e for o, e in zip(run.series.offered[0], run.series.errors[0], strict=True)]
    assert total(failed, run.step_s) == pytest.approx(report.failed, rel=0.05)
    assert max(run.series.mean[0]) / 1000 == pytest.approx(51 * 0.02, rel=0.1)


def test_work_for_callers_that_have_gone_makes_every_answer_late() -> None:
    """Without a limit the queue grows until the server only answers people who left."""
    system = System(
        {"a": Machines(2, 1)}, [(1.0, [Work("a", 0.02)])], growing, 200, 3600, patience=5, seed=3
    )
    clients = {"timeout": "5s", "abandoned_work": True}
    report, run = both(system, 50.0, clients=clients)
    assert total(run.series.served[0], run.step_s) == pytest.approx(len(report.times), rel=0.1)


def test_retries_turn_a_small_overload_into_a_large_one() -> None:
    """10% too much load with two retries: each failure comes back and pushes others out."""
    system = System(
        {"a": Machines(2, 1, most_waiting=20)},
        [(1.0, [Work("a", 0.02)])],
        lambda _: 110.0,
        110,
        900,
        skip=300,
        retries=2,
        seed=9,
    )
    report, run = both(system, 110.0, runtime={"a": {"queue_limit": 20}}, clients={"retries": 2})
    refused = report.refused / (report.offered + report.refused)
    half = len(run.times) // 2
    attempts, offered = run.series.attempts[0][half], run.series.offered[0][half]
    assert attempts / offered == pytest.approx(
        1 + (report.refused - report.failed) / report.offered, rel=0.05
    )
    assert run.series.errors[0][half] == pytest.approx(report.failed / report.offered, abs=0.03)
    assert refused > 0.1


@pytest.mark.parametrize(
    ("top", "rise", "delay"), [(240, 120, 120.0), (140, 600, 0.0), (180, 60, 60.0)]
)
def test_instances_are_added_at_the_same_moments(top: float, rise: float, delay: float) -> None:
    base, start, most, ready = 40.0, 2, 12, 60.0

    def rate(t: float) -> float:
        return base + (top - base) * min(1.0, max(0.0, (t - 600) / rise))

    scaler = Autoscaler("a", start, most, 0.6, 60.0, delay, 3, 99, ready)
    system = System(
        {"a": Machines(start, 2, shared=True)},
        [(1.0, [Work("a", 0.04)])],
        rate,
        top,
        2400,
        front="a",
        autoscaler=scaler,
        seed=1,
    )
    rule = {"min": start, "max": most, "target": 60, "period": 60, "delay": delay}
    rule |= {"points_out": 3, "points_in": 99, "warm_up": 0, "cooldown_out": 0}
    report, run = both(system, base, runtime={"a": {"ready_after": ready, "scaling": rule}})
    changes = run.changes[0]
    assert len(changes) == len(report.launches)
    for change, (at, count) in zip(changes, report.launches, strict=True):
        assert change.at == pytest.approx(at, abs=61), "within one reading of the metric"
        assert change.after == pytest.approx(count, abs=1)


def test_a_backlog_clears_at_the_same_time() -> None:
    """Three times the load for five minutes on one worker, then back."""

    def rate(t: float) -> float:
        return 60.0 if 300 <= t < 600 else 20.0

    system = System({"a": Machines(1, 1)}, [(1.0, [Work("a", 0.025)])], rate, 60, 2400, seed=5)
    report, run = both(system, 20.0)
    # It keeps up with 40 a second: 6,000 wait at 600 s and clear by 900 s.
    longest = max(report.times)
    assert max(run.series.mean[0]) / 1000 == pytest.approx(longest, rel=0.1)

    def clear(waits: list[tuple[float, float]]) -> float:
        return max(t for t, wait in waits if wait > 5)

    counted = clear([(s + t, t) for s, t in zip(report.started, report.times, strict=True)])
    modelled = clear(list(zip(run.times, [m / 1000 for m in run.series.mean[0]], strict=True)))
    assert modelled == pytest.approx(counted, abs=60)


def test_a_quota_refuses_the_same_share() -> None:
    system = System(
        {"a": Machines(4, 4)},
        [(1.0, [Work("a", 0.01)])],
        lambda _: 150.0,
        150,
        600,
        quota=Bucket(100.0, 200.0),
        seed=2,
    )
    report = play(system)
    # The bucket's 200 last four seconds; after that a third is refused.
    assert report.refused / report.offered == pytest.approx(1 / 3, abs=0.02)


def test_a_database_behind_a_connection_pool_is_never_asked_twice() -> None:
    """The queue is in front of the pool; when it clears, the database still does all the work."""

    def rate(t: float) -> float:
        return 75.0 if 300 <= t < 600 else 25.0

    system = System(
        {"a": Machines(1, 4, workers=10), "d": Machines(1, 1, shared=True)},
        [(1.0, [Work("a", 0.001), Work("d", 0.02)])],
        rate,
        75,
        1500,
        front="a",
        seed=5,
    )
    report, run = both(system, 25.0)
    pooled = {
        "a": {"concurrency": None, "connections": [{"to": "aws_instance.d", "per_instance": 10}]}
    }
    _, second = both(system, 25.0, runtime=pooled)
    # 25 a second too many for 300 s leave 7,500 waiting, which take 300 s to clear.
    late = [s + t for s, t in zip(report.started, report.times, strict=True) if t > 5]
    for modelled in (run, second):
        waits = zip(modelled.times, modelled.series.mean[0], strict=True)
        assert max(t for t, ms in waits if ms > 5000) == pytest.approx(max(late), abs=40)
        assert max(modelled.series.mean[0]) / 1000 == pytest.approx(max(report.times), rel=0.1)


@pytest.mark.parametrize("use", [0.7, 1.6])
@pytest.mark.parametrize(
    ("cpu_ms", "query_ms", "database", "connections", "most"),
    [
        pytest.param(10.0, 2.0, 2, 4, 400.0, id="the servers' CPU is full"),
        pytest.param(4.0, 8.0, 2, 4, 250.0, id="the database is full"),
        pytest.param(4.0, 20.0, 32, 3, 300.0, id="every connection is taken"),
    ],
)
def test_workers_with_a_connection_pool(
    use: float, cpu_ms: float, query_ms: float, database: int, connections: int, most: float
) -> None:
    """Whatever is narrowest sets the pace, and nothing behind it gets more than passes it."""
    api = Machines(2, 2, shared=True, workers=8, most_waiting=60, connections=("d", connections))
    rate = most * use
    system = System(
        {"a": api, "d": Machines(1, database, shared=True)},
        [(1.0, [Work("a", cpu_ms / 1000), Work("d", query_ms / 1000)])],
        lambda _: rate,
        rate,
        400,
        skip=100,
        front="a",
        seed=11,
    )
    report, run = both(system, rate, runtime={"a": {"queue_limit": 60}})
    assert run.series.served[0][-1] == pytest.approx(report.throughput, rel=0.05)
    assert run.series.mean[0][-1] / 1000 == pytest.approx(report.mean, rel=0.15)
    assert run.series.errors[0][-1] == pytest.approx(report.failed / report.offered, abs=0.03)
    assert run.series.served[0][-1] == pytest.approx(run.series.served[0][-2], rel=1e-3), "steady"


def test_work_from_elsewhere_slows_the_requests_of_a_group_with_workers() -> None:
    """Two CPUs that also do work for others, which takes none of the group's places."""
    system = System(
        {"a": Machines(1, 2, shared=True)},
        [(0.5, [Work("a", 0.02)]), (0.5, [Work("a", 0.02)])],
        lambda _: 75.0,
        75,
        1200,
        skip=60,
        seed=8,
    )
    model = model_of(system, 75.0, runtime={"a": {"concurrency": 200}})
    # The second kind now belongs to nobody who holds a place.
    model.actions[1].handler = -1
    found = steady_latency(model, [a.rate for a in model.actions], "average")
    assert found[0].mean_ms == pytest.approx(play(system).mean * 1000, rel=0.08)


def test_a_group_that_stays_too_small_after_it_has_grown() -> None:
    """The backlog the first machines had when others joined does not slow new requests twice."""
    scaler = Autoscaler("a", 2, 4, 0.6, 60.0, 60.0, 3, 99, 60.0)
    system = System(
        {"a": Machines(2, 1, shared=True, workers=20, most_waiting=200)},
        [(1.0, [Work("a", 0.02)])],
        lambda t: 40.0 if t < 600 else 250.0,
        250,
        2400,
        front="a",
        autoscaler=scaler,
        seed=4,
    )
    rule = {"min": 2, "max": 4, "target": 60, "period": 60, "delay": 60}
    rule |= {"points_out": 3, "points_in": 99, "warm_up": 0, "cooldown_out": 0}
    settings = {"ready_after": 60, "scaling": rule, "queue_limit": 200}
    report, run = both(system, 40.0, runtime={"a": settings})
    assert total(run.series.served[0], run.step_s) == pytest.approx(len(report.times), rel=0.02)
    late = [t for s, t in zip(report.started, report.times, strict=True) if s > 1500]
    assert run.series.mean[0][-1] / 1000 == pytest.approx(statistics.mean(late), rel=0.1)
