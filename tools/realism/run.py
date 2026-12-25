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
import os
import platform
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml
from app import SPREAD
from containers import Priority, Stack
from loadgen import Sample, run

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
    """

    name: str
    path: str
    api_cpus: float
    db_cpus: float
    env: dict[str, str]
    pool: int
    limit: str


LOW_RATE = 30
"""Requests a second while one request is measured."""

CASES = (
    Case("CPU of the API", "/cpu", 1.0, 1.0, {"CPU_MS": "5"}, 10, "api CPU"),
    Case("CPU of the database", "/query", 1.0, 1.0, {"ROWS": "12000"}, 20, "db CPU"),
    Case("Connection pool", "/slow", 1.0, 1.0, {"SLOW_MS": "40", "POOL": "4"}, 4, "pool"),
    Case("A page: CPU, cache and query", "/page", 1.0, 1.0,
         {"CPU_MS": "4", "ROWS": "12000"}, 20, "db CPU"),
)  # fmt: skip


@dataclass
class Cost:
    """What one request costs when nothing queues, in milliseconds."""

    api_ms: float
    db_ms: float
    wait_ms: float


@dataclass
class Row:
    """One load, predicted and measured; ``share`` is what was sent over the predicted limit."""

    share: float
    asked_per_s: float
    predicted: dict[str, float | None]
    measured: dict[str, float]


@dataclass
class Result:
    """Everything one case gave."""

    case: str
    cost: Cost
    predicted_limit: str
    predicted_per_s: float
    measured_per_s: float
    rows: list[Row] = field(default_factory=list)
    burst: dict[str, float] = field(default_factory=dict)


def watched(stack: Stack, case: Case, rate: float, seconds: float, seed: int) -> dict[str, float]:
    """Send a steady load and return its figures, with the share of the time the servers waited."""
    before = stack.waited_ms()
    sample = play(stack, case, rate, seconds, seed)
    return figures(sample, (stack.waited_ms() - before) / 1000 / seconds)


def play(stack: Stack, case: Case, rate: float, seconds: float, seed: int) -> Sample:
    """Send a steady load."""
    return asyncio.run(run(stack.host, 8000, case.path, lambda _: rate, rate, seconds, seed=seed))


def cost_of(stack: Stack, case: Case, seconds: float) -> Cost:
    """Measure what one request costs, at a load that leaves most of the time idle."""
    play(stack, case, 40, 2, 1)

    def used() -> tuple[float, float]:
        return stack.cpu_ms("api"), stack.cpu_ms("db")

    begin = used()
    time.sleep(3)  # what the containers use with nothing to do, the reading itself included
    middle = used()
    sample = play(stack, case, LOW_RATE, seconds, 2)
    end = used()
    count = len(sample.took) + sample.failed + LOW_RATE  # the first second is not in the sample
    api, db = (
        (end[i] - middle[i] - (middle[i] - begin[i]) * seconds / 3) / count for i in range(2)
    )
    db = max(db, 0.0) if case.path != "/cpu" else 0.0
    # The median hardly sees the few requests that queued behind another one.
    typical = sample.quantile(0.5) / 0.92 if case.path != "/slow" else sample.quantile(0.5)
    return Cost(api, db, max(0.0, typical - api - db))


def definition(case: Case, cost: Cost, rate: float) -> str:
    """Describe the system as a user would."""
    steps: list[dict[str, object]] = [{"do": "compute", "time": f"{cost.api_ms:.4f}ms"}]
    way = cost.wait_ms
    if case.path == "/slow":  # its wait is the query, which holds a connection
        way = 1.0
        held = f"{cost.db_ms + cost.wait_ms - way:.4f}ms"
        steps.append({"do": "db_read", "to": "aws_instance.db", "wait": held})
    elif case.path != "/cpu":
        steps.append({"do": "compute", "to": "aws_instance.db", "time": f"{cost.db_ms:.4f}ms"})
    steps.append({"do": "call", "to": "service.network", "wait": f"{way:.4f}ms"})
    document = {
        "version": 1,
        "drivers": {"rate": {"kind": "count", "value": rate}},
        "services": {"network": {"kind": "api", "description": "Kernel, network and client"}},
        "actions": {
            "request": {
                "rate": "drivers.rate",
                "request": {"at": "aws_instance.api", "steps": steps},
            }
        },
        "runtime": [
            # One event loop does one piece of CPU work at a time, in order.
            {
                "target": "aws_instance.api",
                "vcpus": min(case.api_cpus, 1.0),
                "order": "in_order",
                "variability": SPREAD,
                "connections": [{"to": "aws_instance.db", "per_instance": case.pool}],
            },
            {"target": "aws_instance.db", "vcpus": case.db_cpus, "variability": SPREAD},
        ],
        "clients": {"timeout": "30s", "waits": 0.3},
    }
    return yaml.safe_dump(document, sort_keys=False)


def machine(name: str) -> Resource:
    """Return a server Stackweight knows nothing about but its name."""
    place = Placement(
        region=AttrValue(value="us-east-1", source=Source.CODE),
        zone=AttrValue.unknown("a container"),
    )
    kind = "aws_instance"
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
            resources=[machine("api"), machine("db")],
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


def repeated(times: int, once: Callable[[int], dict[str, float]]) -> dict[str, float]:
    """Return the median of every figure over several runs."""
    found = [once(n) for n in range(times)]
    return {key: statistics.median(f[key] for f in found) for key in found[0]}


def figures(sample: Sample, waited: float) -> dict[str, float]:
    """Return the figures that are compared, and how disturbed the run was."""
    return {
        "mean": sample.mean,
        "p50": sample.quantile(0.5),
        "p95": sample.quantile(0.95),
        "per_s": sample.per_s,
        "offered": sample.offered,
        "waited": waited,
        "generator_late": sample.late_ms,
    }


def measure(
    case: Case, predictor: Predictor, options: argparse.Namespace, parent: str | None
) -> Result:
    """Run one case."""
    env = {**case.env, "POOL": str(case.pool)}
    with Stack(case.api_cpus, case.db_cpus, env, parent) as stack:
        cost = cost_of(stack, case, options.seconds * 2)
        print(f"{case.name}: {cost}", file=sys.stderr)  # noqa: T201
        text = definition(case, cost, 10.0)
        limit, capacity = full_at(predictor.ask(text), 10.0)

        def flood(n: int) -> dict[str, float]:
            return watched(stack, case, capacity * 1.4, options.seconds * 0.7, 50 + n)

        flooded = repeated(options.repeats, flood)
        result = Result(case.name, cost, limit, capacity, flooded["per_s"])
        for share in options.shares:
            rate = capacity * share

            def steady(n: int, rate: float = rate) -> dict[str, float]:
                return watched(stack, case, rate, options.seconds, 100 + n)

            measured = repeated(options.repeats, steady)
            # A short run gets a few percent more or less than it asked for, which matters near
            # the limit, so the prediction is for what was sent.
            predicted = predictor.latency(definition(case, cost, measured["offered"]))
            result.rows.append(Row(measured["offered"] / capacity, rate, predicted, measured))
        result.burst = burst(stack, case, cost, capacity, predictor, options.repeats)
    return result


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


def burst(stack: Stack, case: Case, cost: Cost, capacity: float, predictor: Predictor,
          repeats: int) -> dict[str, float]:  # fmt: skip
    """Play half load, half too much for ten seconds, then half load again."""
    usual, top, begin, end, whole = capacity * 0.5, 1.5, 5.0, 15.0, 32.0
    points = [(0, 0.5), (begin, 0.5), (begin + 0.01, top), (end, top), (end + 0.01, 0.5),
              (whole, 0.5)]  # fmt: skip
    profile = {"kind": "points", "points": [(t, v / 0.5) for t, v in points], "step": 0.5}
    timeline = given(predictor.ask(definition(case, cost, usual), profile).timeline)
    means = timeline.actions[0].mean_ms
    late = 3 * (cost.api_ms + cost.db_ms + cost.wait_ms) + 200
    predicted = {
        "predicted_worst_ms": max(means),
        "predicted_clear_s": max(
            (t for t, m in zip(timeline.times_s, means, strict=True) if m > late), default=0.0
        ),
    }

    def once(n: int) -> dict[str, float]:
        def rate(t: float) -> float:
            return capacity * (top if begin <= t < end else 0.5)

        sample = asyncio.run(
            run(stack.host, 8000, case.path, rate, capacity * top, whole, seed=200 + n)
        )
        seen: dict[int, list[float]] = {}
        for due, took in zip(sample.started, sample.took, strict=True):
            seen.setdefault(int(due * 2), []).append(took)
        worst = max(statistics.mean(v) for v in seen.values())
        return {
            "measured_worst_ms": worst,
            "measured_clear_s": cleared(sample, usual * late / 1000),
        }

    return {**predicted, **repeated(repeats, once)}


def markdown(results: list[Result]) -> str:
    """Return the tables of the documentation page."""
    lines = ["| System | First limit | Full at, predicted | Full at, measured | Off by |",
             "|---|---|---|---|---|"]  # fmt: skip
    for r in results:
        ratio = round(r.predicted_per_s / r.measured_per_s - 1, 2)
        off = f"{ratio:+.0%}" if ratio else "0%"
        lines.append(f"| {r.case} | {r.predicted_limit} | {r.predicted_per_s:.0f}/s "
                     f"| {r.measured_per_s:.0f}/s | {off} |")  # fmt: skip
    lines += ["", "| System | Load | Mean ms, predicted / measured | Median | 95th percentile |",
              "|---|---|---|---|---|"]  # fmt: skip
    for r in results:
        for row in r.rows:
            cells = [f"{row.predicted[k] or 0:.1f} / {row.measured[k]:.1f}"
                     for k in ("mean", "p50", "p95")]  # fmt: skip
            lines.append(f"| {r.case} | {row.share:.0%} | {' | '.join(cells)} |")
    lines += ["", "| System | Worst average in the burst, predicted / measured | Back to normal |",
              "|---|---|---|"]  # fmt: skip
    for r in results:
        b = r.burst
        lines.append(
            f"| {r.case} | {b['predicted_worst_ms']:,.0f} / {b['measured_worst_ms']:,.0f} ms "
            f"| {b['predicted_clear_s']:.1f} / {b['measured_clear_s']:.1f} s |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    """Run the cases asked for and print the tables."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=10, help="length of one run")
    parser.add_argument("--repeats", type=int, default=3, help="runs per figure; the median counts")
    parser.add_argument("--only", help="run only the cases whose endpoint has this name")
    parser.add_argument("--json", type=Path, help="also write everything measured to this file")
    parser.add_argument("--shares", type=float, nargs="+", default=[0.3, 0.5, 0.7, 0.8, 0.9])
    options = parser.parse_args()
    predictor = Predictor()
    priority = Priority()
    try:
        results = [
            measure(case, predictor, options, priority.parent)
            for case in CASES
            if options.only is None or options.only in case.path
        ]
    finally:
        priority.leave()
    about = {
        "date": datetime.now(UTC).isoformat(timespec="minutes"),
        "machine": platform.processor() or platform.machine(),
        "cpus": os.cpu_count(),
        "waited": max(row.measured["waited"] for r in results for row in r.rows),
        "load_average": os.getloadavg(),
    }
    if options.json is not None:
        data = {"about": about, "results": [asdict(r) for r in results]}
        options.json.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(markdown(results))  # noqa: T201
    print(about, file=sys.stderr)  # noqa: T201


if __name__ == "__main__":
    main()
