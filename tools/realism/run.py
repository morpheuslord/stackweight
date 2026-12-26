"""Measure a small real system, describe it to Stackweight, and compare the two.

For each case one low-load run measures what a request costs (CPU time in each container, and
the time that is left when nothing queues). Those figures, the CPU limits and the pool size go
into a definition file, as a user would write it. Stackweight then predicts the load at which
the system is full, the response times on the way there and what a burst does; the same loads
are played against the containers. See ``README.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import platform
import statistics
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import yaml
from app import SPREAD
from containers import CPUS, Priority, Stack
from loadgen import Sample, run
from pace import Sampler, Speed, speeds
from quiet import Noise, Watch, settle

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.load.definitions import compile_definitions
from stackweight.models.parsed_stack import InventoryStats, ParsedStack
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, Source
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario


@dataclass(frozen=True)
class Case:
    """One system and the endpoint that is called.

    Attributes:
        name: Its name in the results.
        path: The endpoint.
        api_cpus: CPU limit of the API; one event loop never uses more than one.
        db_cpus: CPU limit of PostgreSQL.
        env: Settings of the application.
        pool: Connections of the API's pool.
        limit: The limit that should be full first.
        low_rate: Requests a second while one request is measured.
        workers: Workers that take jobs from the queue.
        most_workers: Workers that may be started while a burst lasts.
        cache_mb: Memory of the cache.
    """

    name: str
    path: str
    api_cpus: float
    db_cpus: float
    env: dict[str, str]
    pool: int
    limit: str
    low_rate: float = 30.0
    workers: int = 0
    most_workers: int = 0
    cache_mb: int = 0


JOBS_EACH = 5
"""Jobs waiting for each worker above which more workers are started."""
LOOKS_EVERY_S = 5.0
"""How often the queue is looked at for that."""

ENOUGH = 1500
"""Queries a run at half load should see; by chance their average is then off by a few percent."""

PART_S, LEAD_S, MOST_EVENTS = 105.0, 15.0, 50
"""A prediction takes fifty events, so long runs are predicted in parts; each begins earlier."""

LEAST_SPREAD = 0.05
"""Standard deviation over the average of what is the same for every request."""

LONGEST_S = 300.0
"""The longest run."""

IDLE_MS = 40.0
"""CPU time a second that the containers use at most with nothing to do."""

MOST_PER_S = 5000.0
"""More requests a second than one core can answer: a cost was not measured then."""

CASES = (
    Case("CPU of the API", "/cpu", 1.0, 1.0, {"CPU_MS": "5"}, 10, "api CPU"),
    Case("CPU of the database", "/query", 1.0, 1.0, {"ROWS": "12000"}, 20, "db CPU"),
    Case("Connection pool", "/slow", 1.0, 1.0, {"SLOW_MS": "40", "POOL": "4"}, 4, "pool"),
    Case("A page: CPU, cache and query", "/page", 1.0, 1.0,
         {"CPU_MS": "4", "ROWS": "12000"}, 20, "db CPU"),
    Case("A cache before the database", "/cached", 1.0, 1.0,
         {"CPU_MS": "1", "ROWS": "30000", "KEYS": "6000"}, 20, "db CPU", cache_mb=8),
    Case("A queue with workers", "/job", 1.0, 1.0,
         {"JOB_WAIT_MS": "60", "JOB_CPU_MS": "2"}, 2, "worker requests at once", 8.0, 4),
    Case("Workers added in a burst", "/job", 1.0, 1.0,
         {"JOB_WAIT_MS": "120", "JOB_CPU_MS": "2"}, 2, "worker requests at once", 3.0, 3, 10),
)  # fmt: skip


@dataclass
class Cost:
    """What one request costs when nothing queues, in milliseconds."""

    api_ms: float
    db_ms: float
    wait_ms: float
    missed: float = 1.0
    """Share of the requests that the cache had no answer for."""
    ready_s: float = 0.0
    """Time a new worker takes to start."""


@dataclass
class Row:
    """One load, predicted and measured; ``share`` is what was sent over the predicted limit."""

    share: float
    asked_per_s: float
    measured: dict[str, float]
    """Medians over the runs, the predictions (``predicted_``) and predicted over measured
    (``ratio_``) included."""
    apart: dict[str, float]
    """Standard deviation between the runs over their average, for each figure."""


@dataclass
class Result:
    """Everything one case gave."""

    case: str
    cost: Cost
    predicted_limit: str
    predicted_per_s: float
    measured_per_s: float
    ratio: float = float("nan")
    """Predicted over measured, each run with its own costs."""
    ratio_apart: float = 0.0
    rows: list[Row] = field(default_factory=list)
    burst: dict[str, float] = field(default_factory=dict)
    runs: dict[str, list[dict[str, float]]] = field(default_factory=dict)
    """Every run that counted, by what it was; a median can't say which run was odd."""
    disturbed: list[str] = field(default_factory=list)
    """Runs that counted although something disturbed the machine, and what it was."""


class Runner:
    """Plays loads against one system, throws the warm-up away and repeats disturbed runs."""

    def __init__(self, stack: Stack, case: Case, watch: Watch, options: argparse.Namespace) -> None:
        """Remember what is measured, and how."""
        self.stack, self.case, self.watch = stack, case, watch
        self.warm, self.repeats, self.retries = options.warm, options.repeats, options.retries
        self.disturbed: list[str] = []
        self.kept: dict[str, list[dict[str, float]]] = {}
        self.idle_ms = (0.0, 0.0)
        """CPU time a second that the API and the database use with nothing to do."""
        self.speeds: dict[str, Speed] = {}
        """How fast each machine was in the last run."""

    def play(self, rate: float, seconds: float, seed: int) -> Sample:
        """Send a steady load and count what comes after the warm-up."""
        return self.play_changing(lambda _: rate, rate, seconds + self.warm, seed, self.warm)

    def play_changing(
        self, rate: Callable[[float], float], most: float, seconds: float, seed: int, skip: float
    ) -> Sample:
        """Send a load that changes over time."""
        return asyncio.run(
            run(self.stack.host, 8000, self.case.path, rate, most, seconds, skip=skip, seed=seed)
        )

    def _own_s(self) -> float:
        names = ["api", "db", "cache", *(f"worker{n}" for n in range(self.stack.workers))]
        return sum(self.stack.cpu_ms(name) for name in names) / 1000 + sum(os.times()[:4])

    def steady(self, rate: float, seconds: float, seed: int) -> dict[str, float]:
        """Send a steady load and return its figures, and how disturbed the run was."""
        before = self.stack.waited_ms()
        sample, spent = self.spent(lambda: self.play(rate, seconds, seed))
        whole = seconds + self.warm
        return figures(sample, (self.stack.waited_ms() - before) / 1000 / whole) | spent

    def spent(self, play: Callable[[], Sample]) -> tuple[Sample, dict[str, float]]:
        """Play a load and return with it what one of its requests cost.

        A virtual machine is faster at one moment than at another, by a third and more. What a
        request costs is therefore measured in every run and not once.
        """
        (asked, missed), begun = self.stack.missed(), time.monotonic()
        before = self.stack.cpu_ms("api"), self.stack.cpu_ms("db")
        machines = {name: partial(self.stack.cpu_ms, name) for name in ("api", "db")}
        with Sampler(machines, CPUS) as sampler:
            sample = play()
        after = self.stack.cpu_ms("api"), self.stack.cpu_ms("db")
        asked_now, missed_now = self.stack.missed()
        lasted = time.monotonic() - begun
        api, db = (
            max(after[i] - before[i] - self.idle_ms[i] * lasted, 0.0) / max(sample.sent, 1)
            for i in range(2)
        )
        cached = self.case.path == "/cached"
        for name, idle in zip(machines, self.idle_ms, strict=True):
            seen = [(t - sample.begun, used[name]) for t, used in sampler.seen]
            pieces = [(t - sample.begun, took) for t, took in sampler.pieces[name]]
            self.speeds[name] = speeds(seen, pieces, idle)
        share = (missed_now - missed) / max(asked_now - asked, 1) if cached else 1.0
        return sample, {"missed": share, "api_ms": api, "db_ms": db / max(share, 1e-3)}

    def repeated(
        self, what: str, once: Callable[[int], dict[str, float]]
    ) -> tuple[dict[str, float], dict[str, float]]:
        """Return the median of every figure over several runs, and how far they are apart."""
        kept: list[dict[str, float]] = []
        spare = self.retries
        for n in range(self.repeats + self.retries):
            # The database may still work for callers of the last run that have given up.
            rest(self.stack)
            own = self._own_s()
            self.watch.begin()
            seen = once(n)
            noise = self.watch.end(self._own_s() - own, seen.get("generator_late", 0.0))
            if noise.reasons and spare > 0:
                spare -= 1
                continue
            if noise.reasons:
                self.disturbed.append(f"{what}: {', '.join(noise.reasons)}")
            kept.append(seen)
            if len(kept) == self.repeats:
                break
        self.kept[what] = kept
        # Close to the edge of the range some runs have one and others don't.
        found = {key: [f[key] for f in kept if key in f] for one in kept for key in one}
        middle = {key: statistics.median(values) for key, values in found.items()}
        return middle, {key: spread(values) for key, values in found.items()}


def spread(values: Sequence[float]) -> float:
    """Return how far runs are apart: their standard deviation over their middle.

    A run whose own costs leave no room for its load has no predicted time; it is endless.
    """
    if len(values) < 2 or not (middle := statistics.median(values)):
        return 0.0
    if not all(map(math.isfinite, values)):
        return float("inf")
    return statistics.stdev(values) / middle


def lasting(seconds: float, share: float) -> float:
    """Return how long to play a load, so that chance counts as much as at half load.

    Queues take longer to change the fuller a system is: with one over the square of what is
    left. A run of ten seconds at 90% sees a handful of queues and says little.
    """
    return min(LONGEST_S, seconds * max(1.0, 0.25 / (1 - share) ** 2))


def long_enough(case: Case, cost: Cost, rate: float, seconds: float) -> float:
    """Return how long a run at half load has to be until its slowest part was used often enough."""
    slowest = rate * (cost.missed if case.path == "/cached" else 1.0)
    return max(seconds, ENOUGH / slowest)


def costs_now(case: Case, cost: Cost, seen: Mapping[str, float]) -> Cost:
    """Return ``cost`` with the CPU times that a run saw."""
    db = seen["db_ms"] if case.path not in ("/cpu", "/job") else 0.0
    return replace(cost, api_ms=seen["api_ms"], db_ms=db, missed=seen["missed"])


type Point = tuple[float, float, float, tuple[float, float, float]]
"""A moment: when, requests a second, the average, and the 50th, 95th and 99th percentile."""


def over_time(
    case: Case,
    cost: Cost,
    rate: float,
    load: dict[str, object],
    found: Mapping[str, Speed],
    predictor: Predictor,
    begin: float = 0.0,
) -> list[Point]:
    """Predict a load over time on a machine that is slow every now and then.

    Args:
        case: The system.
        cost: What a request costs on average over the run.
        rate: Requests a second that the load is a multiple of.
        load: The load over time.
        found: How fast each machine was during the run.
        predictor: Who is asked.
        begin: Where in the run the load begins.
    """
    # The machine that is fuller decides; the other one's speed hardly shows.
    name = "db" if cost.db_ms * cost.missed > cost.api_ms else "api"
    speed = Speed([], 1.0) if case.workers else found.get(name, Speed([], 1.0))
    spells = sorted(
        (p for p in speed.spells if p.end > begin),
        key=lambda p: (1 - p.times) * (p.end - p.begin),
    )
    events = [
        {"target": f"aws_instance.{name}", "at": max(p.begin - begin, 0.0),
         "lasts": p.end - max(p.begin, begin), "capacity": 1 / p.times}
        for p in spells[:MOST_EVENTS]
    ]  # fmt: skip
    share = {name: speed.share}
    usual = replace(cost, api_ms=cost.api_ms * share.get("api", 1.0),
                    db_ms=cost.db_ms * share.get("db", 1.0))  # fmt: skip
    asked = predictor.ask(definition(case, usual, rate), {**load, "events": events})
    timeline = given(asked.timeline)
    action = timeline.actions[0]
    return [
        (begin + t, offered, mean, (p50, p95, p99))
        for t, offered, mean, p50, p95, p99 in zip(
            timeline.times_s, action.offered_per_s, action.mean_ms, action.p50_ms, action.p95_ms,
            action.p99_ms, strict=True,
        )
    ]  # fmt: skip


def steadily(
    case: Case,
    cost: Cost,
    rate: float,
    whole: float,
    found: Mapping[str, Speed],
    predictor: Predictor,
) -> list[Point]:
    """Predict a steady load of ``whole`` seconds, in parts with few enough slow spells each."""
    points: list[Point] = []
    since = 0.0
    while since < whole:
        begin, end = max(since - LEAD_S, 0.0), min(since + PART_S, whole)
        flat: dict[str, object] = {
            "kind": "points", "points": [(0, 1.0), (end - begin, 1.0)], "step": 0.5,
        }  # fmt: skip
        spells = {
            name: Speed([p for p in speed.spells if p.begin < end], speed.share)
            for name, speed in found.items()
        }
        part = over_time(case, cost, rate, flat, spells, predictor, begin)
        points += [p for p in part if since <= p[0] < end]
        since = end
    return points


def together(points: Sequence[Point], skip: float) -> dict[str, float]:
    """Return the average, the median and the 95th percentile of all requests after ``skip``."""
    points = [p for p in points if p[0] >= skip]
    count = sum(offered for _, offered, _, _ in points)

    def until(level: float) -> float:
        low, high = 0.0, 4 * max(p99 for *_, (_, _, p99) in points)
        for _ in range(40):
            middle = (low + high) / 2
            under = sum(offered * _under(middle, levels) for _, offered, _, levels in points)
            low, high = (middle, high) if under / count < level else (low, middle)
        return high

    mean = sum(offered * mean for _, offered, mean, _ in points) / count
    return {"mean": mean, "p50": until(0.5), "p95": until(0.95)}


def _under(time_ms: float, levels: tuple[float, float, float]) -> float:
    """Return the share of requests under a time, from three percentiles.

    Between them, what is left falls off like an exponential.
    """
    p50, p95, p99 = levels
    if time_ms <= p50:
        return 0.5 * time_ms / p50
    if time_ms <= p95:
        return 1 - 0.5 * 0.1 ** ((time_ms - p50) / max(p95 - p50, 1e-9))
    return 1 - 0.05 * 0.2 ** ((time_ms - p95) / max(p99 - p95, 1e-9))


def rest(stack: Stack) -> None:
    """Wait until the containers have nothing left to do, a minute at the most."""
    for _ in range(60):
        before = stack.cpu_ms("api") + stack.cpu_ms("db")
        time.sleep(1)
        used = stack.cpu_ms("api") + stack.cpu_ms("db") - before
        if used < IDLE_MS:
            return
    raise RuntimeError("the system does not come to rest")


def cost_of(runner: Runner, seconds: float, predictor: Predictor) -> Cost:
    """Measure what one request costs, at a load that leaves some of the time idle."""
    stack, case = runner.stack, runner.case
    runner.play(case.low_rate, 2, 1)
    rest(stack)

    before = stack.cpu_ms("api"), stack.cpu_ms("db")
    time.sleep(3)
    runner.idle_ms = (
        (stack.cpu_ms("api") - before[0]) / 3,
        (stack.cpu_ms("db") - before[1]) / 3,
    )
    sample, spent = runner.spent(lambda: runner.play(case.low_rate, seconds, 2))
    if not sample.took:
        msg = f"no request to {case.path} was answered"
        raise RuntimeError(msg)
    api, share = spent["api_ms"], spent["missed"]
    db = spent["db_ms"] if case.path not in ("/cpu", "/job") else 0.0
    if db == 0.0 and case.path not in ("/cpu", "/job", "/slow"):
        raise RuntimeError(f"{case.path} uses the database, but no CPU time of it was measured")
    ready = 0.0
    if case.most_workers > case.workers:
        begun = time.monotonic()
        stack.add_worker()
        stack.workers_ready(stack.workers)
        ready = time.monotonic() - begun
    if case.path == "/cached":
        # Hits are most of the requests; the middle one shows the CPU time and the way.
        return Cost(api, db, max(0.0, sample.quantile((1 - share) / 2) - api), share)
    cost = Cost(api, db, 0.0, 1.0, ready)
    if case.workers:
        return replace(cost, wait_ms=max(0.0, sample.quantile(0.5) / 0.92 - api))
    return replace(
        cost, wait_ms=waited(case, cost, sample.offered, sample.quantile(0.5), predictor)
    )


def waited(case: Case, cost: Cost, rate: float, median: float, predictor: Predictor) -> float:
    """Return the time of a request that is neither CPU time nor a queue, in milliseconds.

    Also at a low load some requests queue behind another one: with 15 ms of CPU time and 30
    requests a second the database is half full. So the wait is what the median has on top of the
    CPU times, their variation and the queues they make.
    """
    wait = max(median - cost.api_ms - cost.db_ms, 0.0)
    for _ in range(12):
        found = predictor.latency(definition(case, replace(cost, wait_ms=wait), rate))["p50"]
        if found is None:
            raise RuntimeError(f"{case.path} is full at {rate} requests a second")
        before, wait = wait, max(wait + median - found, 0.0)
        if abs(wait - before) < 0.01:
            break
    return wait


def definition(
    case: Case, cost: Cost, rate: float, missed: float | None = None, *, grows: bool = False
) -> str:
    """Describe the system as a user would.

    Args:
        case: The system.
        cost: What a request costs.
        rate: Requests a second.
        missed: Share of the requests that miss the cache at this load, from its metrics.
        grows: Whether workers are added while jobs wait.
    """
    if case.workers:
        return _queue_definition(case, cost, rate, grows=grows)
    steps: list[dict[str, object]] = [{"do": "compute", "time": f"{cost.api_ms:.4f}ms"}]
    way = cost.wait_ms
    # Only the work that is asked for varies, not what every request needs besides.
    burnt = float(case.env.get("CPU_MS", "0")) if case.path in ("/cpu", "/page", "/cached") else 0.0
    varies = (
        max(SPREAD * min(burnt / cost.api_ms, 1.0), LEAST_SPREAD) if cost.api_ms > 0 else SPREAD
    )
    query = {"do": "compute", "to": "aws_instance.db", "time": f"{cost.db_ms:.4f}ms"}
    if case.path == "/slow":  # its wait is the query, which holds a connection
        way = 1.0
        held = f"{max(cost.db_ms + cost.wait_ms - way, 0.0):.4f}ms"
        steps.append({"do": "db_read", "to": "aws_instance.db", "wait": held})
    elif case.path == "/cached":
        steps.append({**query, "share": cost.missed if missed is None else missed, "on_miss": True})
    elif case.path != "/cpu":
        steps.append(query)
    steps.append({"do": "call", "to": "service.network", "wait": f"{way:.4f}ms"})
    request = {"rate": "drivers.rate", "request": {"at": "aws_instance.api", "steps": steps}}
    runtime: list[dict[str, object]] = [
        # One event loop does one piece of CPU work at a time, in order.
        {
            "target": "aws_instance.api",
            "vcpus": min(case.api_cpus, 1.0),
            "order": "in_order",
            "variability": round(varies, 3),
            "connections": [{"to": "aws_instance.db", "per_instance": case.pool}],
        },
        {"target": "aws_instance.db", "vcpus": case.db_cpus, "variability": SPREAD},
    ]
    # A query that sleeps always takes as long; the way through the kernel does not.
    return _document(rate, request, runtime, LEAST_SPREAD if case.path == "/slow" else 0.3)


def _queue_definition(case: Case, cost: Cost, rate: float, *, grows: bool) -> str:
    """Describe workers that take one job at a time from a queue."""
    worker: dict[str, object] = {
        "target": "aws_instance.worker",
        "instances": case.workers,
        "vcpus": 1,
        "concurrency": 1,
        "variability": SPREAD,
    }
    if grows:
        worker["ready_after"] = f"{cost.ready_s:.2f}s"
        worker["scaling"] = {
            "min": case.workers,
            "max": case.most_workers,
            "metric": "queue",
            "target": JOBS_EACH,
            "period": LOOKS_EVERY_S,
            "delay": 0,
            "points_out": 1,
            "points_in": 1000,
            "cooldown_out": 0,
            "warm_up": 0,
        }
    busy = float(case.env["JOB_CPU_MS"])
    steps = [
        {"do": "queue_message", "to": "aws_sqs_queue.jobs", "wait": "0ms"},
        {"do": "compute", "time": f"{busy}ms"},
        {"do": "call", "to": "service.network", "wait": f"{max(cost.wait_ms - busy, 0.0):.4f}ms"},
    ]
    job = {"rate": "drivers.rate", "runs_on": "aws_instance.worker", "request": {"steps": steps}}
    return _document(rate, job, [worker], SPREAD)


def _document(
    rate: float,
    action: Mapping[str, object],
    runtime: Sequence[Mapping[str, object]],
    waits: float,
) -> str:
    document = {
        "version": 1,
        "drivers": {"rate": {"kind": "count", "value": rate}},
        "services": {"network": {"kind": "api", "description": "Kernel, network and client"}},
        "actions": {"request": dict(action)},
        "runtime": [dict(entry) for entry in runtime],
        "clients": {"timeout": "30s", "waits": waits},
    }
    return yaml.safe_dump(document, sort_keys=False)


def machine(name: str, kind: str = "aws_instance") -> Resource:
    """Return a server or a queue Stackweight knows nothing about but its name."""
    place = Placement(
        region=AttrValue(value="us-east-1", source=Source.CODE),
        zone=AttrValue.unknown("a container"),
    )
    return Resource(address=f"{kind}.{name}", provider="aws", type=kind, name=name, mode="managed",
                    attributes={}, placement=place)  # fmt: skip


class Predictor:
    """Asks Stackweight."""

    def __init__(self) -> None:
        """Load the catalog and the benchmarks; there are no prices."""
        self.evaluator = Evaluator(
            Catalog.load_builtin(), SnapshotPriceSource.load([]), LibraryBenchmarks.load_builtin()
        )
        self.stack = ParsedStack(
            schema_version="1.0",
            tool_version="realism",
            stack_kind="terraform",
            created_at=datetime.now(UTC),
            resources=[
                machine("api"),
                machine("db"),
                machine("worker"),
                machine("jobs", "aws_sqs_queue"),
            ],
            edges=[],
            unknowns=[],
            inventory=InventoryStats(files_total=1, files_parsed=1, files_skipped=0),
            warnings=[],
        )

    def ask(self, text: str, profile: dict[str, object] | None = None) -> Evaluation:
        """Evaluate a definition, with a load over time when given."""
        inputs = {"load_profile": profile} if profile is not None else {}
        scenario = Scenario.model_validate({"name": "realism", "load_inputs": inputs})
        return self.evaluator.evaluate(
            self.stack, scenario, compile_definitions(text), with_sweep=False
        )

    def latency(self, text: str) -> dict[str, float | None]:
        """Return the response times of a definition's one action."""
        load = given(self.ask(text).load)
        entry = load.latency[0]
        return {"mean": entry.mean_ms, "p50": entry.p50_ms, "p95": entry.p95_ms}


def given[T](part: T | None) -> T:
    """Return a part of an evaluation that is there because a definition was given."""
    if part is None:
        raise RuntimeError("the evaluation has no load")
    return part


def full_at(evaluation: Evaluation, rate: float) -> tuple[str, float]:
    """Return the first limit to be full and the requests a second at which it is."""
    first = given(evaluation.load).limits[0]
    name = first.address.removeprefix("aws_instance.")
    label = "pool" if first.limit == "pool_connections" else f"{name} {first.label}"
    return label, rate * (first.holds_until or float("inf"))


def figures(sample: Sample, disturbed: float) -> dict[str, float]:
    """Return the figures that are compared, and how disturbed the run was."""
    return {
        "mean": sample.mean,
        "p50": sample.quantile(0.5),
        "p95": sample.quantile(0.95),
        "per_s": sample.per_s,
        "missed_per_s": sample.missed_within / sample.seconds,
        "offered": sample.offered,
        "waited": disturbed,
        "generator_late": sample.late_ms,
    }


def measure(
    case: Case,
    predictor: Predictor,
    options: argparse.Namespace,
    parent: str | None,
    watch: Watch,
) -> Result:
    """Run one case."""
    env = {**case.env, "POOL": str(case.pool)}
    growing = case.most_workers > case.workers
    with Stack(
        case.api_cpus, case.db_cpus, env, parent, workers=case.workers, cache_mb=case.cache_mb
    ) as stack:
        runner = Runner(stack, case, watch, options)
        cost = cost_of(runner, options.seconds * 2, predictor)
        print(f"{case.name}: {cost}", file=sys.stderr)  # noqa: T201
        if growing:
            limit, capacity = full_at(predictor.ask(definition(case, cost, 1.0)), 1.0)
            result = Result(case.name, cost, limit, capacity, float("nan"))
        else:
            result = _steps(case, predictor, options, runner, cost)
            result.burst = burst(runner, cost, result.predicted_per_s, predictor)
    if growing:
        # Each run starts with the first workers again.
        result.burst = growth(case, cost, result.predicted_per_s, predictor, options, parent)
    result.disturbed, result.runs = runner.disturbed, runner.kept
    return result


def _steps(
    case: Case, predictor: Predictor, options: argparse.Namespace, runner: Runner, cost: Cost
) -> Result:
    """Measure where a system is full, and its response times on the way there."""
    limit, capacity = full_at(predictor.ask(definition(case, cost, 1.0)), 1.0)
    if capacity > MOST_PER_S:
        raise RuntimeError(f"{limit} would be full at {capacity:,.0f} requests a second")

    def flood(n: int) -> dict[str, float]:
        found = runner.steady(capacity * 1.4, options.seconds * 0.7, 50 + n)
        then = definition(case, costs_now(case, cost, found), 1.0)
        if case.path == "/cached":
            # What the cache answers never waits for the database, so with a load that is too much
            # more is answered than the database allows for: count what it does itself.
            found["per_s"] = found["missed_per_s"] / found["missed"]
        found["full_at"] = full_at(predictor.ask(then), 1.0)[1]
        found["ratio"] = found["full_at"] / found["per_s"]
        return found

    flooded, flooded_apart = runner.repeated("overload", flood)
    result = Result(case.name, cost, limit, flooded["full_at"], flooded["per_s"])
    result.ratio, result.ratio_apart = flooded["ratio"], flooded_apart["ratio"]
    half = long_enough(case, cost, capacity * 0.5, options.seconds)
    for share in options.shares:
        rate = capacity * share

        def steady(n: int, rate: float = rate, share: float = share) -> dict[str, float]:
            found = runner.steady(rate, lasting(half, share), 100 + n)
            # A short run gets a few percent more or less than it asked for, which matters near
            # the limit, so the prediction is for what was sent, at the speed of that moment.
            now = costs_now(case, cost, found)
            asked = predictor.ask(definition(case, now, found["offered"]))
            load = given(asked.load)
            entry = load.latency[0]
            found["share"] = found["offered"] / full_at(asked, found["offered"])[1]
            steady_ms = {"mean": entry.mean_ms, "p50": entry.p50_ms, "p95": entry.p95_ms}
            whole = lasting(half, share) + options.warm
            points = steadily(case, now, found["offered"], whole, runner.speeds, predictor)
            followed = together(points, options.warm)
            for key, value in steady_ms.items():
                # At one speed, as the tables of the app say it, and at the speeds of the run.
                found[f"steady_{key}"] = value or float("inf")
                found[f"predicted_{key}"] = followed[key]
                found[f"ratio_{key}"] = found[f"predicted_{key}"] / found[key]
            low, high = entry.p95_low_ms, entry.p95_high_ms
            if low is not None and high is not None:
                found["in_range"] = float(low <= found["p95"] <= high)
            return found

        measured, apart = runner.repeated(f"{share:.0%} load", steady)
        result.rows.append(Row(measured["share"], rate, measured, apart))
    return result


def growth(
    case: Case,
    cost: Cost,
    capacity: float,
    predictor: Predictor,
    options: argparse.Namespace,
    parent: str | None,
) -> dict[str, float]:
    """Play three times what the first workers can do, and start more while jobs wait."""
    usual, times, begin, end, whole = capacity * 0.5, 6.0, 10.0, 50.0, 70.0
    points = [(0, 1.0), (begin, 1.0), (begin + 0.01, times), (end, times), (end + 0.01, 1.0),
              (whole, 1.0)]  # fmt: skip
    profile: dict[str, object] = {"kind": "points", "points": points, "step": 1.0}
    asked = predictor.ask(definition(case, cost, usual, grows=True), profile)
    timeline = given(asked.timeline)
    means = timeline.actions[0].mean_ms
    late = 3 * cost.wait_ms + 200
    pool = next(p for p in timeline.pools if p.address.startswith("aws_instance.worker"))
    found: list[dict[str, float]] = []
    for n in range(options.repeats):
        env = {**case.env, "POOL": str(case.pool)}
        with Stack(case.api_cpus, case.db_cpus, env, parent, workers=case.workers) as stack:
            done = threading.Event()
            scaler = threading.Thread(target=_scale, args=(stack, case, done))
            scaler.start()
            try:
                sample = asyncio.run(
                    run(stack.host, 8000, case.path,
                        lambda t: usual * (times if begin <= t < end else 1.0),
                        usual * times, whole, seed=300 + n)
                )  # fmt: skip
            finally:
                done.set()
                scaler.join()
            found.append(
                {
                    "measured_worst_ms": _worst(sample),
                    "measured_clear_s": cleared(sample, usual * late / 1000),
                    "measured_workers": float(stack.workers),
                }
            )
    return {
        "predicted_worst_ms": max(means),
        "predicted_clear_s": _last(timeline.times_s, means, late),
        "predicted_workers": max(pool.serving),
        **{key: statistics.median(f[key] for f in found) for key in found[0]},
    }


def _scale(stack: Stack, case: Case, done: threading.Event) -> None:
    """Do what an autoscaler that follows the queue does: look, compare, start workers."""
    while not done.wait(LOOKS_EVERY_S):
        there = stack.ready_workers()
        wanted = min(math.ceil(stack.queued() / JOBS_EACH), case.most_workers)
        if stack.queued() / max(there, 1) > JOBS_EACH:
            for _ in range(wanted - stack.workers):
                stack.add_worker()


def _worst(sample: Sample) -> float:
    """Return the average of the worst half second."""
    seen: dict[int, list[float]] = {}
    for due, took in zip(sample.started, sample.took, strict=True):
        seen.setdefault(int(due * 2), []).append(took)
    return max(statistics.mean(v) for v in seen.values())


def _last(times: Sequence[float], means: Sequence[float], late: float) -> float:
    """Return the last moment at which answers take longer than ``late``."""
    return max((t for t, m in zip(times, means, strict=True) if m > late), default=0.0)


def cleared(sample: Sample, usual: float) -> float:
    """Return when the requests in progress were last more than ``usual``.

    This counts requests instead of looking at their times, because a server does not always
    answer in the order of arrival: then the old ones wait while new ones are quick.
    """
    moves = [(due, 1) for due in sample.started]
    moves += [
        (due + took / 1000, -1) for due, took in zip(sample.started, sample.took, strict=True)
    ]
    present, last = 0, 0.0
    for when, change in sorted(moves):
        present += change
        if present > usual:
            last = when
    return last


def burst(runner: Runner, cost: Cost, capacity: float, predictor: Predictor) -> dict[str, float]:
    """Play half load, half too much for ten seconds, then half load again."""
    case = runner.case
    usual, top, begin, end, whole = capacity * 0.5, 1.5, 5.0, 15.0, 32.0
    points = [(0, 0.5), (begin, 0.5), (begin + 0.01, top), (end, top), (end + 0.01, 0.5),
              (whole, 0.5)]  # fmt: skip
    profile: dict[str, object] = {
        "kind": "points", "points": [(t, v / 0.5) for t, v in points], "step": 0.5
    }  # fmt: skip

    def once(n: int) -> dict[str, float]:
        def rate(t: float) -> float:
            return capacity * (top if begin <= t < end else 0.5)

        sample, spent = runner.spent(
            lambda: runner.play_changing(rate, capacity * top, whole, 200 + n, 1.0)
        )
        now = costs_now(case, cost, spent)
        played = over_time(case, now, usual, profile, runner.speeds, predictor)
        means = [p[2] for p in played]
        late = 3 * (now.api_ms + now.db_ms + now.wait_ms) + 200
        return {
            "predicted_worst_ms": max(means),
            "predicted_clear_s": _last([p[0] for p in played], means, late),
            "measured_worst_ms": _worst(sample),
            "measured_clear_s": cleared(sample, usual * late / 1000),
        }

    return runner.repeated("burst", once)[0]


def markdown(results: list[Result]) -> str:
    """Return the tables of the documentation page."""
    lines = ["| System | First limit | Full at, predicted | Full at, measured | Off by |",
             "| --- | --- | --- | --- | --- |"]  # fmt: skip
    for r in results:
        if not r.rows:
            continue
        lines.append(f"| {r.case} | {r.predicted_limit} | {r.predicted_per_s:.0f}/s "
                     f"| {r.measured_per_s:.0f}/s | {r.ratio - 1:+.0%} ({r.ratio_apart:.0%}) |"
                     )  # fmt: skip
    lines += ["", "| System | Load | Mean ms, predicted / measured: off by (runs apart) | Median "
              "| 95th percentile |", "| --- | --- | --- | --- | --- |"]  # fmt: skip
    for r in results:
        for row in r.rows:
            m = row.measured
            cells = [f"{m[f'predicted_{k}']:.1f} / {m[k]:.1f}: {m[f'ratio_{k}'] - 1:+.0%} "
                     f"({row.apart[f'ratio_{k}']:.0%})"
                     for k in ("mean", "p50", "p95")]  # fmt: skip
            lines.append(f"| {r.case} | {row.share:.0%} | {' | '.join(cells)} |")
    lines += ["", "| System | Worst average in the burst, predicted / measured | Back to normal |",
              "| --- | --- | --- |"]  # fmt: skip
    for r in results:
        b = r.burst
        lines.append(
            f"| {r.case} | {b['predicted_worst_ms']:,.0f} / {b['measured_worst_ms']:,.0f} ms "
            f"| {b['predicted_clear_s']:.1f} / {b['measured_clear_s']:.1f} s |"
        )
        if "predicted_workers" in b:
            lines.append(f"| {r.case}: most workers | {b['predicted_workers']:.0f} / "
                         f"{b['measured_workers']:.0f} | |")  # fmt: skip
    disturbed = [f"- {r.case}, {what}" for r in results for what in r.disturbed]
    if disturbed:
        lines += ["", "Disturbed, so not to be trusted:", "", *disturbed]
    return "\n".join(lines) + "\n"


def keep(path: Path | None, results: list[Result], calm: Noise) -> None:
    """Write everything measured so far."""
    about = {
        "date": datetime.now(UTC).isoformat(timespec="minutes"),
        "machine": platform.processor() or platform.machine(),
        "cpus": os.cpu_count(),
        "waited": max((row.measured["waited"] for r in results for row in r.rows), default=0.0),
        "busy_before": asdict(calm),
        "load_average": os.getloadavg(),
    }
    if path is not None:
        data = {"about": about, "results": [asdict(r) for r in results]}
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    """Run the cases asked for and print the tables."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=30, help="length of one run")
    parser.add_argument("--warm", type=float, default=5, help="seconds before it that don't count")
    parser.add_argument("--repeats", type=int, default=5, help="runs per figure; the median counts")
    parser.add_argument("--retries", type=int, default=3, help="disturbed runs to play again")
    parser.add_argument("--anyway", action="store_true", help="measure on a busy machine as well")
    parser.add_argument("--only", help="run only cases with this in their endpoint or name")
    parser.add_argument("--skip", type=int, default=0, help="cases at the start to leave out")
    parser.add_argument("--json", type=Path, help="also write everything measured to this file")
    parser.add_argument("--shares", type=float, nargs="+", default=[0.3, 0.5, 0.7, 0.8, 0.9])
    options = parser.parse_args()
    predictor, watch = Predictor(), Watch()
    calm = settle(watch)
    if calm.reasons and not options.anyway:
        parser.exit(2, f"This machine is too busy to measure on: {', '.join(calm.reasons)}.\n"
                       "Stop the other work, or use --anyway to try the tool out.\n")  # fmt: skip
    priority = Priority()
    results: list[Result] = []
    try:
        for case in CASES[options.skip :]:
            if options.only is None or options.only in f"{case.path} {case.name}":
                results.append(measure(case, predictor, options, priority.parent, watch))
                keep(options.json, results, calm)  # a later case may fail
    finally:
        priority.leave()
    print(markdown(results))  # noqa: T201


if __name__ == "__main__":
    main()
