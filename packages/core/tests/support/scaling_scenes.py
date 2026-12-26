"""Matrix 6: a stack as code, its load, and the same system played request by request.

A :class:`Scene` holds the files of a stack in one format, the definition a person would write
beside it, and the instances, balancer and autoscaler as :mod:`support.fleet` and
:mod:`support.autoscalers` play them. :func:`check` parses the files, asks Stackweight, plays the
scene a few times and compares.

The tolerances are those of the other matrices: 15% for response times up to 90% load, 2 points
or 5% for the share that fails, one instance or 10% for a count, one reading of the metric for a
moment. Cost is held to 2%. Where chance makes the runs differ, two standard errors are added.
"""

from __future__ import annotations

import math
import statistics
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any, Final

import yaml

from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.scenario.evaluator import Evaluation
from stackweight.timeline.result import ActionSeries, PoolSeries, Timeline
from support.autoscalers import NodeAutoscaler
from support.fleet import Fleet
from support.matrix import Check, average, close, rules, within
from support.matrix_checks import evaluate, in_region, read
from support.shape_simulator import Counted, World
from support.small_systems import write

__all__ = ["Flow", "Part", "Played", "Scene", "check", "parsed", "played"]

_MINUTE: Final = 60.0
_LIMIT: Final = 0.15
_COST: Final = 0.02
_BUSY: Final = 0.9
_SAME: Final = 0.95
"""Share of the minutes in which the count has to be right."""

type Player = Callable[["Stage"], None]


@dataclass(frozen=True)
class Part:
    """One group of a scene.

    Attributes:
        address: Its address in Stackweight.
        fleet: Makes it.
        scaler: Makes what changes its number; ``slow`` asks for the slowest reading of a rule that
            its platform leaves open.
        price: Dollars an hour for one instance; None when the group itself is not priced.
        nodes: The address of the machines below it.
    """

    address: str
    fleet: Callable[[World], Fleet]
    scaler: Callable[[Fleet, bool], Any] | None = None
    price: float | None = None
    nodes: str = ""
    node_price: float = 0.0


@dataclass(frozen=True)
class Flow:
    """An action: its share of the requests, and the parts that handle them with their weights."""

    action: str
    to: tuple[tuple[int, float], ...] = ((0, 1.0),)
    share: float = 1.0


@dataclass(frozen=True, repr=False)
class Scene:
    """One combination.

    Attributes:
        name: What it is.
        expected: What must come out, in words.
        files: The stack.
        definition: The definition file without its load over time.
        usual: Requests a second that the points are a multiple of.
        points: ``(seconds, multiple)``.
        parts: The groups.
        flows: The actions.
        env: The environment whose value files are used.
        events: Things that go wrong, for the definition.
        happens: The same for the simulator.
        fixed: Dollars an hour of everything else, from and to.
        reading: Seconds between two readings of the metric.
        first: What fails first, by hand; empty when the simulator decides that nothing does.
        open_rule: The platform doesn't document how it removes instances, so both readings count.
        starts: The moment the load begins, for plans by the clock.
        timed: Whether response times are compared.
        before: Seconds that the opening load is there before the scene begins. The model starts
            from a system that has been running for hours, so a group whose opening load moves it
            has to have moved.
        repeats: The load is the same every day, which a forecast needs: AWS makes it from the
            days before.
        runs: Times it is played.
        step: Seconds of a simulated step; 288 of them when not given.
        more: Further checks of the scene's own.
    """

    name: str
    expected: str
    files: Mapping[str, str | dict[str, Any]]
    definition: dict[str, Any]
    usual: float
    points: tuple[tuple[float, float], ...]
    parts: tuple[Part, ...]
    flows: tuple[Flow, ...] = (Flow("go"),)
    env: str = ""
    events: tuple[dict[str, Any], ...] = ()
    happens: Player | None = None
    fixed: tuple[float, float] = (0.0, 0.0)
    reading: float = 60.0
    first: str = ""
    open_rule: bool = False
    starts: str = ""
    timed: bool = True
    before: float = 0.0
    repeats: bool = False
    runs: int = 3
    step: float | None = None
    more: Callable[[Scene, ParsedStack, Evaluation, list[Stage]], list[Check]] | None = None

    def __repr__(self) -> str:
        """Keep a failed test readable: its files are long."""
        return f"Scene({self.name!r})"

    @property
    def lasts(self) -> float:
        """Seconds played."""
        return self.points[-1][0]

    def rate(self, t: float) -> float:
        """Return the requests a second at a moment."""
        t = min(max(t, 0.0), self.lasts)
        for (a, x), (b, y) in pairwise(self.points):
            if t <= b:
                return self.usual * (x + (y - x) * (t - a) / (b - a))
        return self.usual * self.points[-1][1]

    @property
    def text(self) -> str:
        """The whole definition file."""
        profile: dict[str, Any] = {
            "kind": "points",
            "points": [list(p) for p in self.points],
            "duration": self.lasts,
            "step": self.step or max(5.0, self.lasts / 288),
            "repeats": self.repeats,
        }
        if self.starts:
            profile["starts"] = self.starts
        if self.events:
            profile["events"] = list(self.events)
        return yaml.safe_dump({**self.definition, "load_profile": profile}, sort_keys=False)


@dataclass
class Stage:
    """One run of a scene."""

    world: World
    fleets: list[Fleet]
    scalers: list[Any]
    counted: Counted
    lasts: float
    paid: list[float] = field(default_factory=list)
    node_paid: list[float] = field(default_factory=list)


type Played = list[Stage]


def played(scene: Scene, runs: int | None = None) -> Played:
    """Play a scene; with an open rule every second run takes the slowest reading of it."""
    out = []
    count = runs or (scene.runs + scene.runs % 2 if scene.open_rule else scene.runs)
    for n in range(count):
        world = World(9000 + n)
        world.now = -scene.before
        fleets = [p.fleet(world) for p in scene.parts]
        slow = scene.open_rule and n % 2 == 1
        scalers = [
            p.scaler(f, slow) if p.scaler is not None else None
            for p, f in zip(scene.parts, fleets, strict=True)
        ]
        stage = Stage(world, fleets, scalers, Counted(0.0, seconds=scene.lasts), scene.lasts)
        for scaler in scalers:
            if scaler is not None:
                scaler.begin()
        if scene.happens is not None:
            scene.happens(stage)

        def arrives(scene: Scene = scene, stage: Stage = stage) -> None:
            dice = stage.world.random
            kind = (
                dice.choices(range(len(scene.flows)), [f.share for f in scene.flows])[0]
                if len(scene.flows) > 1
                else 0
            )
            to = scene.flows[kind].to
            part = to[0][0] if len(to) == 1 else dice.choices([p for p, _ in to],
                                                              [w for _, w in to])[0]  # fmt: skip
            fleet = stage.fleets[part]
            stage.world.start(
                fleet.request(stage.counted, kind)
                if fleet.queue is None
                else fleet.message(stage.counted)
            )

        most = scene.usual * max(m for _, m in scene.points)
        if scene.before:
            world.at(0.0, lambda s=stage: _begins(s))
        world.arrivals(scene.rate, most * 1.0001, scene.lasts, arrives)
        world.run(scene.lasts)
        for fleet, scaler in zip(fleets, scalers, strict=True):
            stage.paid.append(fleet.finish().paid)
            nodes = getattr(scaler, "nodes", None)
            stage.node_paid.append(nodes.finish() if isinstance(nodes, NodeAutoscaler) else 0.0)
        out.append(stage)
    return out


def _begins(stage: Stage) -> None:
    """Forget what was counted before the scene; the instances and their requests stay."""
    stage.counted.offered = stage.counted.failed = 0
    for fleet in stage.fleets:
        served = fleet.served
        served.counts, served.paid = [(0.0, served.counts[-1][1])], 0.0
        served.came_at, served.failed_at = [], []


def options_for(files: Mapping[str, Any], env: str, root: Path) -> ParseOptions:
    """Choose an environment as ``--env`` does; Terraform can be told its file as well."""
    if not env:
        return in_region()
    if "environment" in ParseOptions.model_fields:
        return in_region(environment=env)
    if f"infra/{env}.tfvars" in files:
        return in_region(var_files=[root / f"infra/{env}.tfvars"])
    msg = f"there is no way to choose the environment {env}"
    raise LookupError(msg)


def parsed(scene: Scene) -> ParsedStack:
    """Parse the files of a scene in the environment it names."""
    with tempfile.TemporaryDirectory() as folder:
        root = write(Path(folder), scene.files)
        return read(root, options_for(scene.files, scene.env, root))


# -- comparing -----------------------------------------------------------------------------------


def _noise(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    return 2 * statistics.stdev(values) / math.sqrt(len(values))


def _count(steps: list[tuple[float, float]], a: float, b: float) -> list[float]:
    """Return every count there is between two moments."""
    before = [n for t, n in steps if t <= a]
    return [*before[-1:], *(n for t, n in steps if a < t < b)] or [steps[0][1]]


def _at(times: list[float], step: float, values: list[float], a: float, b: float) -> list[float]:
    return [v for t, v in zip(times, values, strict=True) if t < b and t + step > a]


def _pool(timeline: Timeline, address: str) -> PoolSeries | None:
    if "." not in address:  # a type, which stands last in the address of a playbook's task
        return next((p for p in timeline.pools if address in p.address.split(".")), None)
    name = address.partition("[")[0]
    return next((p for p in timeline.pools if p.address.partition("[")[0] == name), None)


def _counts(
    timeline: Timeline, address: str, runs: list[list[tuple[float, float]]], lasts: float,
    reading: float,
) -> list[Check]:  # fmt: skip
    """Compare a count over time: how many at most, when it first grows, and minute by minute."""
    pool = _pool(timeline, address)
    step = lasts / len(timeline.times_s)
    tops = [max(n for _, n in run) for run in runs]
    moves = any(len(run) > 1 for run in runs)
    if pool is None:
        said = "no series, so it does not change"
        return [Check(f"{address}: instances", not moves, said,
                      f"up to {statistics.fmean(tops):.3g}", "simulator")]  # fmt: skip
    top = statistics.fmean(tops)
    out = [close(f"{address}: most instances", max(pool.serving), top,
                 max(1.0, 0.1 * top) + _noise(tops), "simulator")]  # fmt: skip
    grows = [next((t for t, n in run if n > run[0][1]), None) for run in runs]
    begun = [t for t in grows if t is not None]
    found = next(
        (t for t, n in zip(timeline.times_s, pool.serving, strict=True) if n > pool.serving[0]),
        None,
    )
    if len(begun) == len(runs):
        first = statistics.fmean(begun)
        out.append(close(f"{address}: first one added serves, s", found or math.inf, first,
                         reading + step + _noise(begun), "simulator"))  # fmt: skip
    elif not begun:
        out.append(Check(f"{address}: grows", found is None, f"{found}", "never", "simulator"))
    right, seen = 0, 0
    for minute in range(int(lasts / _MINUTE)):
        a, b = minute * _MINUTE, (minute + 1) * _MINUTE
        near = [_count(run, max(a - reading, 0.0), b + reading) for run in runs]
        low, high = min(map(min, near)), max(map(max, near))
        here = average(got := _at(timeline.times_s, step, pool.serving, a, b), [1.0] * len(got))
        seen += 1
        right += low - max(1.0, 0.1 * low) <= here <= high + max(1.0, 0.1 * high)
    said = f"{right} of {seen} minutes as played"
    out.append(
        Check(f"{address}: instances over time", right >= _SAME * seen, said, f"{_SAME:.0%}",
              "simulator")
    )  # fmt: skip
    return out


def _busy(scene: Scene, stage: Stage, n: int) -> float:
    """Return the busiest group's offered work in a minute, as a share of what serves then."""
    a, b = n * _MINUTE, (n + 1) * _MINUTE
    worst = 0.0
    for fleet in stage.fleets:
        came = sum(a <= t < b for t in fleet.served.came_at)
        least = min(_count(fleet.served.counts, a, b))
        room = least * (fleet.cores if fleet.queue is None else fleet.each)
        worst = max(worst, came * fleet.work / _MINUTE / room if room else math.inf if came else 0)
    return worst


def _hardest(scene: Scene, stages: Played) -> float:
    """Return the most that the load by its curve is of what serves, at any moment of any run."""
    worst = 0.0
    whole = sum(f.share for f in scene.flows)
    for n in range(len(scene.parts)):
        share = sum(
            f.share / whole * w / sum(x for _, x in f.to)
            for f in scene.flows
            for part, w in f.to
            if part == n
        )
        for stage in stages:
            fleet = stage.fleets[n]
            for t in range(0, int(scene.lasts), 5):
                room = _count(fleet.served.counts, t, t)[0] * (fleet.each or fleet.cores)
                need = scene.rate(t) * share * fleet.work
                worst = max(worst, need / room if room else math.inf if need else 0.0)
    return worst


def _quiet(scene: Scene, stages: Played) -> list[int]:
    """Return the minutes in which no run is over 90% busy, nor was in the three before."""
    size = int(scene.lasts / _MINUTE)
    busy = [max(_busy(scene, s, n) for s in stages) for n in range(size)]
    return [n for n in range(size) if max(busy[max(0, n - 3) : n + 1]) <= _BUSY]


def _times(scene: Scene, timeline: Timeline, stages: Played, quiet: list[int]) -> list[Check]:
    out: list[Check] = []
    step = scene.lasts / len(timeline.times_s)
    if len(quiet) < 5:
        return out
    for kind, flow in enumerate(scene.flows):
        action = next((a for a in timeline.actions if a.action == flow.action), None)
        if action is None:
            out.append(Check(f"{flow.action}: is there", False, "no", "yes", "rule"))
            continue
        means, tails, weights = [], [], [0.0] * len(quiet)
        for stage in stages:
            took: dict[int, list[float]] = {n: [] for n in quiet}
            c = stage.counted
            for begun, time, k in zip(c.started, c.times, c.kinds, strict=True):
                if k == kind and (n := int(begun / _MINUTE)) in took:
                    took[n].append(time)
            every = sorted(t for times in took.values() for t in times)
            means.append(statistics.fmean(every))
            each = [sorted(took[n]) for n in quiet]
            sizes = [len(times) for times in each]
            weights = [a + b for a, b in zip(weights, sizes, strict=True)]
            tails.append(average([t[int(0.95 * len(t))] if t else 0.0 for t in each], sizes))
        for name, played_, series in (("average", means, action.mean_ms),
                                      ("95th percentile", tails, action.p95_ms)):  # fmt: skip
            found = average([_mean_of(timeline, action, series, n, step) for n in quiet], weights)
            wanted = statistics.fmean(played_)
            out.append(within(f"{flow.action}: {name} up to 90%", found / 1000, wanted, _LIMIT,
                              "simulator", _LIMIT * wanted + _noise(played_)))  # fmt: skip
    return out


def _mean_of(
    timeline: Timeline, action: ActionSeries, series: list[float], n: int, step: float
) -> float:
    a, b = n * _MINUTE, (n + 1) * _MINUTE
    served = _at(timeline.times_s, step, action.served_per_s, a, b)
    return average(_at(timeline.times_s, step, series, a, b), [s + 1e-9 for s in served])


def _cost(scene: Scene, found: Evaluation, stages: Played) -> list[Check]:
    """Compare what the time costs with instance-hours times the price list."""
    if all(p.price is None and not p.node_price for p in scene.parts):
        return []
    assert found.timeline is not None
    cost = found.timeline.cost
    if cost is None:
        return [Check("cost of the time", False, "none", "a figure", "by hand")]
    each = []
    for stage in stages:
        sums = zip(scene.parts, stage.paid, stage.node_paid, strict=True)
        each.append(sum(s * (p.price or 0) + n * p.node_price for p, s, n in sums) / 3600)
    hours = scene.lasts / 3600
    low = high = statistics.fmean(each)
    noise = _noise(each)
    if scene.open_rule:
        quick, slow = statistics.fmean(each[0::2]), statistics.fmean(each[1::2])
        low, high = min(quick, slow), max(quick, slow)
        noise = max(_noise(each[0::2]), _noise(each[1::2]))
    low, high = low + scene.fixed[0] * hours, high + scene.fixed[1] * hours
    total = float(cost.total_usd)
    ok = low * (1 - _COST) - noise <= total <= high * (1 + _COST) + noise
    wanted = f"{low:.4g}" if high - low < 0.001 * high else f"{low:.4g} to {high:.4g}"
    return [Check("cost of the time, $", ok, f"{total:.4g}",
                  f"{wanted} ± {_COST:.0%} + {noise:.2g}", "by hand")]  # fmt: skip


def check(scene: Scene) -> list[Check]:
    """Run one scene."""
    stack = parsed(scene)
    found = evaluate(stack, scene.text)
    timeline = found.timeline
    assert timeline is not None
    out = rules(timeline)
    stages = played(scene)
    came = statistics.fmean(s.counted.offered for s in stages)
    step = scene.lasts / len(timeline.times_s)
    offered = step * sum(sum(a.offered_per_s) for a in timeline.actions)
    out.append(within("requests that come in", offered, came, 0.02, "simulator",
                      0.02 * came + _noise([s.counted.offered for s in stages])))  # fmt: skip
    for n, part in enumerate(scene.parts):
        counts = [s.fleets[n].served.counts for s in stages]
        out += _counts(timeline, part.address, counts, scene.lasts, scene.reading)
        if part.nodes:
            nodes = [s.scalers[n].nodes.counts for s in stages]
            out += _counts(timeline, part.nodes, nodes, scene.lasts, 60.0)
    shares = [s.counted.failed / s.counted.offered for s in stages]
    lost = statistics.fmean(shares)
    failed = step * sum(
        o * e for a in timeline.actions for o, e in zip(a.offered_per_s, a.error_rate, strict=True)
    )
    failed /= max(offered, 1e-9)
    out.append(close("share that fails", failed, lost, max(0.02, 0.05 * lost) + _noise(shares),
                     "simulator"))  # fmt: skip
    if scene.first:
        broken = [f.address or "" for f in timeline.findings if f.severity == "breaks"]
        named = broken[0].partition("[")[0] if broken else "nothing"
        out.append(Check("what fails first", named == scene.first, named, scene.first, "by hand"))
    quiet = _quiet(scene, stages)
    if lost == 0 and _hardest(scene, stages) <= _BUSY:
        out.append(Check("nothing breaks", timeline.summary.holds,
                         str(timeline.summary.first_problem), "None", "simulator"))  # fmt: skip
    if scene.timed:
        out += _times(scene, timeline, stages, quiet)
    out += _cost(scene, found, stages)
    if scene.more is not None:
        out += scene.more(scene, stack, found, stages)
    return out
