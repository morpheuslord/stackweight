"""Play random systems, ask Stackweight about the same ones, and say how far the two are apart.

Playing is slow and the figures do not change with the model, so :func:`counted` and
:func:`counted_spike` return plain data that can be kept, and :func:`compare` and
:func:`compare_spike` judge the model against it as often as needed.
"""

from __future__ import annotations

import random
import statistics
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any, Final

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.profiles import Curve
from stackweight.timeline.schema import LoadProfileDef
from stackweight.timeline.simulate import simulate
from stackweight.timeline.steady import limits_at, steady_latency, steady_state
from support import linked, node_spikes, shapes, spikes
from support.estimating import MemoryPrices
from support.kubernetes import prices
from support.modelled import model_from
from support.shape_simulator import Counted

NODE_SIZES: Final = node_spikes.SIZES

__all__ = [
    "NODE_SIZES",
    "Compared",
    "compare",
    "compare_spike",
    "counted",
    "counted_spike",
    "evaluator",
    "table",
]

FIGURES: Final = ("average", "median", "95th", "99th")
_OVER: Final = 1.35
_HOLDS_BACK: Final = ("pool", "workers", "functions", "limited")
"""Shapes that refuse or queue what is too much, so an overload shows what they can do."""
_LINKED: Final = tuple(linked.SHAPES)
"""Shapes that do so when their first service takes only so many requests at once."""
_BUCKET: Final = 30
_IS_FULL: Final = 0.97
_FAILS: Final = 0.001
"""More than one request in a thousand fails: the system did not hold."""


@dataclass
class Compared:
    """How far the model is off for one system.

    Attributes:
        times: Average, median, 95th and 99th percentile of each kind of request, as shares.
        noise: Two standard errors of what was counted, of the same figures.
        inside: Whether the 95th percentile of each run is in the range that is given.
        chance: How far two runs of the simulator itself are apart in the average.
        breaks: How far off the most it carries is, as a share.
        first: Whether the first limit is named right.
        errors: How far off the share of failed requests is.
        spike: For loads that jump: worst average, seconds until normal, instances, and whether
            both say requests fail.
    """

    use: float = 0.0
    times: list[tuple[float, ...]] = field(default_factory=list)
    noise: list[tuple[float, ...]] = field(default_factory=list)
    inside: list[bool] = field(default_factory=list)
    chance: float = 0.0
    breaks: float | None = None
    first: bool | None = None
    errors: float | None = None
    spike: dict[str, float] = field(default_factory=dict)


def _figures(times: list[float]) -> tuple[float, ...]:
    times = sorted(times)
    n = len(times)
    return (sum(times) / n, *(times[int(q * n)] for q in (0.5, 0.95, 0.99)))


def _by_kind(run: Counted) -> dict[int, tuple[float, ...]]:
    found: dict[int, list[float]] = {}
    for time, kind in zip(run.times, run.kinds, strict=True):
        found.setdefault(kind, []).append(time)
    return {kind: _figures(times) for kind, times in found.items()}


def _holds_back(kind: str, use: dict[str, float]) -> bool:
    return kind in _HOLDS_BACK or (kind in _LINKED and "workers" in use)


def counted(
    kind: str, seed: int, requests: int, use: float | None = None, runs: int = 2
) -> dict[str, Any]:
    """Play a random system overloaded once, and ``runs`` times at a load, a random one if not
    given.
    """
    shape = shapes.draw(kind, seed)
    over = shape.play(_OVER * shape.full, requests, seed)
    full = over.throughput if _holds_back(kind, over.use) else shape.full
    use = random.Random(seed).uniform(0.3, 0.93) if use is None else use
    played = [shape.play(use * full, requests, seed + n + 1) for n in range(runs)]
    return {
        "kind": kind,
        "seed": seed,
        "use": use,
        "rate": use * full,
        "over": (over.throughput, over.use, over.failed / max(over.offered, 1)),
        "runs": [(_by_kind(r), r.use, r.failed / max(r.offered, 1)) for r in played],
    }


def _broken(kind: str, data: dict[str, Any]) -> tuple[float, str]:
    """Return the most a system carried and the limit that was full."""
    throughput, use, _ = data["over"]
    if _holds_back(kind, use):
        # A full CPU or database fills the connections and the workers before it with requests
        # that wait, never the other way round. So what is full furthest behind is the cause.
        inner = {name: used for name, used in use.items() if name not in ("workers", "pool")}
        for names in (inner, {"pool"} & set(use)):
            first = max(names, key=lambda name: use[name], default="")
            if first and use[first] > _IS_FULL:
                return throughput, first
        return throughput, "workers" if "workers" in use else max(use, key=lambda n: use[n])
    # Nothing holds requests back here, so the limit used most is full when the load has grown
    # by what it has left.
    used = {name: statistics.mean(r[1][name] for r in data["runs"]) for name in use}
    first = max(used, key=lambda name: used[name])
    return data["rate"] / used[first], first


def compare(data: dict[str, Any]) -> Compared:
    """Compare the model with what :func:`counted` returned."""
    kind, rate = data["kind"], data["rate"]
    shape = shapes.draw(kind, data["seed"])
    for name in data["over"][1]:
        shape.measured[name] = statistics.mean(run[1][name] for run in data["runs"])
    model, _ = model_from(shape.text(rate), shape.resources)
    rates = [a.rate for a in model.actions]
    settled = steady_state(model, rates)
    found = {entry.action: entry for entry in steady_latency(model, rates, "average", settled)}
    out = Compared(use=data["use"])
    every = [run[0] for run in data["runs"]]
    one, two = every[:2]
    for n, name in enumerate(shape.kinds):
        if any(n not in run for run in every):
            continue
        entry = found[name]
        out.chance = max(out.chance, abs(one[n][0] / two[n][0] - 1))
        if entry.mean_ms is None:
            out.times.append((1.0,) * 4)
            out.noise.append((0.0,) * 4)
            continue
        figures = (entry.mean_ms, entry.p50_ms or 0, entry.p95_ms or 0, entry.p99_ms or 0)
        counts = [[run[n][k] for run in every] for k in range(len(FIGURES))]
        wanted = [statistics.mean(c) for c in counts]
        out.times.append(tuple(ms / 1000 / w - 1 for ms, w in zip(figures, wanted, strict=True)))
        root = len(every) ** 0.5
        out.noise.append(
            tuple(2 * statistics.stdev(c) / root / w for c, w in zip(counts, wanted, strict=True))
        )
        if entry.p95_low_ms is not None and entry.p95_high_ms is not None:
            low, high = entry.p95_low_ms / 1000, entry.p95_high_ms / 1000
            out.inside += [low <= tail <= high for tail in counts[2]]
    most, first = _broken(kind, data)
    top = limits_at(model, settled, settled)[0]
    out.first = (top.address.partition("[")[0].partition("#")[0], top.limit) == shape.limits[first]
    if kind == "functions":  # nothing waits, so chance refuses some before the limit is full
        over, _ = model_from(shape.text(_OVER * shape.full), shape.resources)
        run = simulate(over, Curve(60.0, [1.0] * 5, False))
        out.breaks = run.series.served[0][-1] / most - 1
        out.errors = run.series.errors[0][-1] - data["over"][2]
    else:
        out.breaks = (top.holds_until or 1e9) * rate / most - 1
    if kind == "limited":
        over, _ = model_from(shape.text(_OVER * shape.full), shape.resources)
        run = simulate(over, Curve(600.0, [1.0] * 5, False))
        out.errors = run.series.errors[0][-1] - data["over"][2]
    return out


def counted_spike(kind: str, seed: int, runs: int = 2) -> dict[str, Any]:
    """Play a random system under its spike a few times."""
    spike = spikes.draw(kind, seed)
    out = []
    for n in range(runs):
        run = spike.play(seed * 10 + n)
        size = int(spike.lasts / _BUCKET)
        sums, counts = [0.0] * size, [0] * size
        for begun, took in zip(run.started, run.times, strict=True):
            if (bucket := int(begun / _BUCKET)) < size:
                sums[bucket] += took
                counts[bucket] += 1
        means = [a / b if b else 0.0 for a, b in zip(sums, counts, strict=True)]
        most = [max(n for _, n in run.series[name]) for name in ("instances", "nodes")
                if name in run.series]  # fmt: skip
        out.append((run.failed / run.offered, means, *most))
    return {"kind": kind, "seed": seed, "runs": out}


_EVALUATOR: list[Evaluator] = []


@cache
def _sized() -> Evaluator:
    """Return an evaluator with the price list that says how big the nodes of a cluster are."""
    with tempfile.TemporaryDirectory() as folder:
        source = prices(Path(folder))
    return Evaluator(Catalog.load_builtin(), source, LibraryBenchmarks.load_builtin())


def evaluator() -> Evaluator:
    """Return an evaluator without prices, made once."""
    if not _EVALUATOR:
        _EVALUATOR.append(
            Evaluator(Catalog.load_builtin(), MemoryPrices(), LibraryBenchmarks.load_builtin())
        )
    return _EVALUATOR[0]


def _until_normal(means: Sequence[float], over: float) -> float:
    late = [n for n, mean in enumerate(means) if mean > over]
    return (late[-1] + 1) * _BUCKET if late else 0.0


def average_run(data: dict[str, Any]) -> list[float]:
    """Return the average time of each half minute over all runs."""
    return [statistics.fmean(moment) for moment in zip(*(r[1] for r in data["runs"]), strict=True)]


def compare_spike(data: dict[str, Any]) -> Compared:
    """Compare the model with what :func:`counted_spike` returned."""
    spike = spikes.draw(data["kind"], data["seed"])
    profile = LoadProfileDef.model_validate(spike.profile)
    scenario = Scenario(name="x", load_inputs=LoadInputs(load_profile=profile))
    timeline = (
        (_sized() if spike.nodes else evaluator())
        .evaluate(
            spike.stack,
            scenario,
            compile_definitions(spike.text),
            with_sweep=False,
        )
        .timeline
    )
    if timeline is None:
        msg = "a profile gives a timeline"
        raise ValueError(msg)
    action = timeline.actions[0]
    failed = sum(o * e for o, e in zip(action.offered_per_s, action.error_rate, strict=True))
    failed /= sum(action.offered_per_s)
    buckets: dict[int, list[float]] = {}
    for time, mean in zip(timeline.times_s, action.mean_ms, strict=True):
        buckets.setdefault(int(time / _BUCKET), []).append((mean or 0.0) / 1000)
    means = [statistics.mean(buckets[n]) for n in sorted(buckets)]
    pool = next((p for p in timeline.pools if p.address.partition("[")[0] == spike.pool), None)
    counted_failed = statistics.mean(r[0] for r in data["runs"])
    # The model gives the average over all that could happen, so its worst moment is compared with
    # that of the average run. The worst of a single run has luck in it: at 97% load twice as much.
    worst = max(average_run(data))
    over = max(1.0 + 3 * float(spike.known.get("work", 0.1)), 0.2 * worst)
    clear = statistics.mean(_until_normal(r[1], over) for r in data["runs"])
    out = Compared(errors=failed - counted_failed)
    out.spike = {"same": float((failed > _FAILS) == (counted_failed > _FAILS))}
    if worst > over:
        out.spike["worst"] = max(means) / worst - 1
    if worst > 2 * over:
        out.spike["clear"] = _until_normal(means, over) - clear
    if pool is not None and data["kind"] != "flushed":
        out.spike["instances"] = max(pool.serving) - statistics.mean(r[2] for r in data["runs"])
    if spike.nodes and pool is not None:
        there = next(p for p in timeline.pools if p.address == spike.nodes)
        out.spike["nodes"] = max(there.serving) - statistics.mean(r[3] for r in data["runs"])
    if len(data["runs"]) > 1:
        one, two = (max(r[1]) for r in data["runs"][:2])
        out.chance = abs(one / max(two, 1e-9) - 1)
    return out


def _spread(values: Sequence[float], unit: float = 100.0) -> str:
    if not values:
        return "-"
    sizes = sorted(abs(v) * unit for v in values)
    top = sizes[min(len(sizes) - 1, int(0.9 * len(sizes)))]
    return f"{statistics.median(sizes):.1f} / {top:.1f}"


def table(rows: Sequence[Compared], *, spike: bool = False) -> list[str]:
    """Return the cells of one row: half are off by less than, and nine of ten by less than."""
    if spike:
        return [
            str(len(rows)),
            f"{100 * statistics.mean(r.spike['same'] for r in rows):.0f}%",
            _spread([r.errors for r in rows if r.errors is not None]),
            _spread([r.spike["worst"] for r in rows if "worst" in r.spike]),
            _spread([r.spike["clear"] for r in rows if "clear" in r.spike], 1.0),
            _spread([r.spike["instances"] for r in rows if "instances" in r.spike], 1.0),
        ]
    cells = [str(len(rows))]
    cells += [_spread([t[n] for r in rows for t in r.times]) for n in range(len(FIGURES))]
    cells.append(_spread([r.breaks for r in rows if r.breaks is not None]))
    cells.append(f"{100 * statistics.mean(bool(r.first) for r in rows):.0f}%")
    cells.append(_spread([r.chance for r in rows]))
    return cells
