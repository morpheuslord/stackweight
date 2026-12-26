"""Matrix 1: every way load changes over time, at every level.

Twelve loads, each with its busiest moment at none, 50, 80, 90, 100 and 300% of what the system
carries. The system is as small as it can be, two machines of one CPU that refuse the 101st
request, so that whatever is off is off because of the load. The curves are written out here a
second time, by hand, and every request is played by :mod:`support.shape_simulator`.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from itertools import pairwise
from typing import Any, Final

from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.scenario.evaluator import Evaluation
from stackweight.scenario.model import Scenario
from stackweight.timeline.profiles import points_from_csv
from stackweight.timeline.schema import LoadProfileDef
from support.comparing import evaluator
from support.matrix import Case, Check, average, close, rules, within
from support.scenarios import make_stack
from support.shape_simulator import Cache, Counted, Cpu, Program, World
from support.shapes import document, machines_named, milliseconds

LEVELS: Final = (0.0, 0.5, 0.8, 0.9, 1.0, 3.0)
MACHINES: Final = 2
ROOM: Final = 100
"""Requests that may wait at one machine."""
_BUCKETS: Final = 60
_BUSY: Final = 0.9
_LIMIT: Final = 0.15
KNOWN: Final[dict[str, str]] = {
    "week, 90%": "a request takes 50 s here, so ten minutes hold about 20 of them",
    "week, 100%": "a request takes 50 s here, so ten minutes hold about 20 of them",
    "emptied cache, 300%": "the simulator stops before every request it let in is answered: 400 "
    "queries wait 48 minutes on average, and the slowest of those that come last are not counted",
    "half the group gone, 100%": "at exactly 100% it is chance when a backlog is gone",
}
"""Combinations that miss a target, and why; they may pass by chance."""
_HOUR: Final = 3600.0
_DAY: Final = 24 * _HOUR

type Rate = Callable[[float], float]


@dataclass(frozen=True)
class Load:
    """A load over time, told twice.

    Attributes:
        name: What it is.
        profile: How Stackweight is told.
        rate: The same as a multiple of the average, by hand.
        lasts: Seconds played.
        top: The highest multiple.
        repeats: It starts again when it ends.
        others: The share of the work done by a job with a curve of its own.
        slower: Share of its capacity one group has left, from when to when.
        cold: When the cache is emptied.
    """

    name: str
    profile: dict[str, Any]
    rate: Rate
    lasts: float
    top: float
    repeats: bool = False
    job: Rate | None = None
    half: tuple[float, float] | None = None
    cold: float | None = None
    absolute: bool = False
    known: dict[str, Any] = field(default_factory=dict)


def _joined(points: list[tuple[float, float]]) -> Rate:
    def at(t: float) -> float:
        if t <= points[0][0]:
            return points[0][1]
        for (a, x), (b, y) in pairwise(points):
            if t <= b:
                return x + (y - x) * (t - a) / (b - a)
        return points[-1][1]

    return at


def _bell(top: float, low: float, hour: float) -> Rate:
    """A day whose average is 1; the exponent is found by trying."""

    def curve(power: float, t: float) -> float:
        turn = 0.5 + 0.5 * math.cos(2 * math.pi * (t / _DAY - hour / 24))
        return low + (top - low) * float(turn**power)

    def mean(power: float) -> float:
        return statistics.fmean(curve(power, _DAY * n / 960) for n in range(960))

    least, most = 0.01, 200.0
    for _ in range(60):
        middle = math.sqrt(least * most)
        least, most = (middle, most) if mean(middle) > 1 else (least, middle)
    return partial(curve, least)


def loads() -> list[Load]:
    """Return the twelve loads."""
    day = _bell(2.5, 0.3, 14)
    weekdays = [1.2, 1.2, 1.2, 1.2, 1.2, 0.6, 0.4]
    week_day = _bell(2.0, 0.4, 14)
    spike = _joined([(1800, 1), (1920, 4), (3720, 4), (3840, 1)])
    late = _joined([(50_400, 1), (50_700, 2), (57_900, 2), (58_200, 1)])
    ramp = _joined([(1800, 1), (5400, 5)])
    points = [(0.0, 1.0), (900.0, 1.4), (1800.0, 3.0), (2700.0, 0.8), (3600.0, 2.0),
              (5400.0, 1.0), (7200.0, 1.0)]  # fmt: skip
    night = _joined([(3600, 0), (3660, 6), (5460, 6), (5520, 0)])

    def launch(t: float) -> float:
        if t < 1860:
            return 1 + 4 * max(0.0, (t - 1800) / 60)
        return 1 + 4 * float(0.5 ** ((t - 1860) / 1800))

    minutes = [40, 42, 60, 95, 140, 180, 200, 190, 150, 100, 70, 50, 45, 40, 40, 40, 40, 40, 40, 40]
    seen = [m / statistics.fmean(minutes) for m in minutes]
    rows = "\n".join(f"2026-12-01T{18 + n // 6}:{n % 6}0:00Z,{m}" for n, m in enumerate(minutes))
    traffic = [(600.0 * n, s) for n, s in enumerate(seen)]
    return [
        Load("steady", {"kind": "steady", "duration": 7200}, lambda _: 1.0, 7200, 1),
        Load("day", {"kind": "day", "peak": 2.5, "peak_hour": 14}, day, _DAY, 2.5, True),
        Load(
            "week",
            {"kind": "week", "peak": 2, "trough": 0.4, "peak_hour": 14, "days": weekdays},
            lambda t: week_day(t) * weekdays[int(t % (7 * _DAY) // _DAY)],
            7 * _DAY,
            2.4,
            True,
        ),
        Load(
            "launch",
            {"kind": "launch", "to": 5, "at": 1800, "rise": 60, "half_life": 1800,
             "duration": 12_600},
            launch, 12_600, 5,
        ),
        Load(
            "spike",
            {"kind": "spike", "to": 4, "at": 1800, "rise": 120, "hold": 1800, "fall": 120,
             "duration": 9000},
            spike, 9000, 4,
        ),
        Load(
            "ramp",
            {"kind": "ramp", "to": 5, "at": 1800, "rise": 3600, "duration": 9000},
            ramp, 9000, 5,
        ),
        Load(
            "points", {"kind": "points", "points": points, "repeats": False},
            _joined(points), 7200, 3,
        ),
        Load(
            "imported traffic", {"kind": "points", "unit": "requests_per_minute"},
            _joined(traffic), traffic[-1][0], max(seen), absolute=True,
            known={"csv": "time,requests\n" + rows, "mean": statistics.fmean(minutes)},
        ),
        Load(
            "job at night",
            {"kind": "steady", "duration": 9000,
             "per_action": {"job": {"kind": "spike", "begin": 0, "to": 6, "at": 3600, "rise": 60,
                                    "hold": 1800, "fall": 60}}},
            lambda _: 1.0, 9000, 1, job=night,
        ),
        Load(
            "spike on a day",
            {"kind": "spike", "to": 2, "at": 50_400, "rise": 300, "hold": 7200, "fall": 300,
             "duration": _DAY, "on_day": True, "peak": 2.5, "peak_hour": 14},
            lambda t: late(t) * day(t), _DAY, 5,
        ),
        Load(
            "emptied cache",
            {"kind": "steady", "duration": 9000, "cold_cache": {"at": 1800}},
            lambda _: 1.0, 9000, 1, cold=1800.0,
        ),
        Load(
            "half the group gone",
            {"kind": "steady", "duration": 9000,
             "events": [{"target": "aws_instance.api", "at": 1800, "lasts": 900,
                         "capacity": 0.5}]},
            lambda _: 1.0, 9000, 1, half=(1800.0, 2700.0),
        ),
    ]  # fmt: skip


@dataclass
class Played:
    """The system of a case, and what the simulator counted in each of some runs."""

    load: Load
    level: float
    requests: int
    work: float = 0.0
    base: float = 0.0
    runs: list[Counted] = field(default_factory=list)
    miss: float = 0.1
    fills: float = 0.0
    keys: int = 2000

    def __post_init__(self) -> None:
        """Choose the size of a request so that about ``requests`` are played."""
        busy = self.load.lasts * MACHINES * max(self.level, 0.5) / self.load.top
        self.work = busy / self.requests
        if self.load.job is not None:
            busy = self.load.lasts * MACHINES * max(self.level, 0.5) / 2
            self.work = busy / self.requests
        self.base = self.level * MACHINES / self.work / self.load.top
        if self.load.job is not None:
            self.base = self.level * MACHINES / self.work / 2

    @property
    def front(self) -> float:
        """CPU time of a request at the machines; with a cache the database is what fills up."""
        return self.work if self.load.cold is None else 0.1 * self.work

    @property
    def job_work(self) -> float:
        return 5 * self.work

    @property
    def job_rate(self) -> float:
        """At its busiest the job takes as much CPU as everything else."""
        return self.base * self.work / self.job_work / 6

    def busy(self, t: float) -> float:
        """Return the load at a moment as a share of what the machines carry."""
        work = self.base * self.load.rate(t) * self.work
        if self.load.job is not None:
            work += self.job_rate * self.load.job(t) * self.job_work
        if self.load.cold is not None:  # the database: every query takes ``query``
            return self.level
        room = MACHINES
        if self.load.half is not None and self.load.half[0] <= t < self.load.half[1]:
            room *= 0.5
        return work / room

    @property
    def query(self) -> float:
        """Database time of a miss: at the level asked for, it is that busy."""
        return self.level / self.base / self.miss if self.base else self.work


def _play(p: Played, seed: int) -> Counted:
    load, world = p.load, World(seed)
    before = min(4 * _HOUR if load.repeats else 0.2 * load.lasts, 2000 * p.work)
    if not load.repeats and p.busy(0.0) > 0.85:  # close to full it takes long to settle
        before = 3 * _HOUR
    world.now = -before
    counted = Counted(begun=0.0, seconds=load.lasts)
    api = [Cpu(world, 1.0) for _ in range(MACHINES)]
    for cpu in api:
        cpu._since, cpu._round = world.now, -(10**9)
    serving = [MACHINES]
    db = Cpu(world, 1.0)
    db._since = world.now
    store = Cache(world, p.keys, 0.8, int(0.75 * p.keys), 1e12)
    if load.cold is not None:
        for _ in range(30_000):
            if not store.get(key := store.key()):
                store.put(key)
        world.at(load.cold, store.flush)

    def rate(t: float) -> float:
        return p.base * load.rate(t % load.lasts if load.repeats else min(max(t, 0), load.lasts))

    def request(work: float, kind: int) -> Program:
        born = world.now
        mine = 0 <= born < load.lasts  # what comes later keeps the last ones company
        counted.offered += mine
        cpu = world.random.choice(api[: serving[0]])
        if len(cpu.jobs) >= ROOM + 1:
            counted.failed += mine
            return
        yield cpu.work(world.draw(work, 1))
        if load.cold is not None and not store.get(key := store.key()):
            if len(db.jobs) >= 401:
                counted.failed += mine
                return
            yield db.work(world.draw(p.query, 1))
            store.put(key)
        if mine:
            counted.answered(born, world.now, kind)

    after = load.lasts + 3 * ROOM * p.work
    if load.half is not None:

        def serve(machines: int) -> None:
            serving[0] = machines

        world.at(load.half[0], lambda: serve(MACHINES // 2))
        world.at(load.half[1], lambda: serve(MACHINES))
    if p.base > 0:
        world.arrivals(rate, p.base * load.top * 1.0001, after,
                       lambda: world.start(request(p.front, 0)))  # fmt: skip
        if (job := load.job) is not None:
            world.arrivals(lambda t: p.job_rate * job(max(t, 0.0)), p.job_rate * 6, after,
                           lambda: world.start(request(p.job_work, 1)))  # fmt: skip
    world.run(after)
    return counted


def _miss(p: Played) -> tuple[float, float]:
    """Return the usual share of misses and how long the cache takes to fill on a quiet day."""
    trial = Cache(World(5), p.keys, 0.8, int(0.75 * p.keys), 1e12)
    step = p.load.lasts / 300
    shares: list[float] = []
    for _ in range(3000):
        trial.asked = trial.missed = 0
        for _ in range(max(1, round(p.base * step))):
            if not trial.get(key := trial.key()):
                trial.put(key)
        shares.append(trial.missed / trial.asked)
    usual = statistics.fmean(shares[-1000:])
    fills = next(n for n in range(3000)
                 if statistics.fmean(shares[n : n + 5]) < usual + 0.05 * (1 - usual))  # fmt: skip
    return usual, max(fills, 1) * step


def _definitions(p: Played) -> dict[str, Any]:
    at = "aws_instance.api"
    steps: list[dict[str, Any]] = [{"do": "compute", "time": milliseconds(p.front)}]
    runtime: list[dict[str, Any]] = [
        {"target": at, "vcpus": 1, "order": "shared", "queue_limit": ROOM}
    ]
    if p.load.cold is not None:
        steps.append({"do": "compute", "to": "aws_instance.db", "time": milliseconds(p.query),
                      "share": p.miss, "on_miss": True})  # fmt: skip
        runtime.append({"target": "aws_instance.db", "vcpus": 1, "order": "shared",
                        "queue_limit": 400})  # fmt: skip
    actions = {"go": {"rate": f"{p.base:.12f}", "request": {"at": at, "steps": steps}}}
    if p.load.job is not None:
        job = [{"do": "compute", "time": milliseconds(p.job_work)}]
        actions["job"] = {"rate": f"{p.job_rate:.12f}", "request": {"at": at, "steps": job}}
    # Nobody gives up: the simulated clients don't either.
    return document(actions, runtime, clients={"waits": 0.5, "timeout": "240h"})


def estimate(p: Played, **more: Any) -> Evaluation:
    """Ask Stackweight about the system of a case."""
    import yaml

    profile = dict(p.load.profile)
    if p.load.absolute:
        csv = "\n".join(
            line
            if n == 0
            else f"{line.partition(',')[0]},"
            f"{float(line.partition(',')[2]) / p.load.known['mean'] * p.base * 60:.9f}"
            for n, line in enumerate(str(p.load.known["csv"]).splitlines())
        )
        profile["points"] = [list(row) for row in points_from_csv(csv)]
    if p.load.cold is not None:
        profile["cold_cache"] = {
            "at": p.load.cold,
            "warms_in": max(p.fills, 1.0),
            "popularity": 0.8,
        }
    db = machines_named("db", 1) if p.load.cold is not None else []
    return evaluator().evaluate(
        make_stack(machines_named("api", MACHINES) + db),
        Scenario(name="x", load_inputs=LoadInputs(
            load_profile=LoadProfileDef.model_validate(profile))),
        compile_definitions(yaml.safe_dump(_definitions(p) | more, sort_keys=False)),
        with_sweep=False,
    )  # fmt: skip


def _quiet(p: Played, size: float) -> list[int]:
    """Return the buckets with at most 90% load in which nothing is left of an overload."""
    if p.load.cold is not None and p.level > 0:
        hours = [n for n in range(_BUCKETS) if (n + 1) * size < p.load.cold]
        return hours if p.level <= _BUSY else []
    out: list[int] = []
    clear = 0.0
    for n in [*range(_BUCKETS), *range(_BUCKETS)] if p.load.repeats else range(_BUCKETS):
        most = max(p.busy((n + k / 8) * size) for k in range(9))
        here = p.busy((n + 0.5) * size)
        if most > _BUSY:
            # Everything that waits, and as long again; the queues are at most full.
            left = MACHINES * (ROOM if most > 0.99 else 30) * p.work / MACHINES
            clear = 2 * left
        elif clear > 0:
            clear -= size * (1 - here)
        elif n not in out and here > 0:
            out.append(n)
    return out


def check(load: Load, level: float, requests: int, runs: int) -> list[Check]:
    """Run one case."""
    p = Played(load, level, requests)
    if load.cold is not None and p.base > 0:
        p.miss, p.fills = _miss(p)
    timeline = estimate(p).timeline
    assert timeline is not None
    out = rules(timeline)
    action = next(a for a in timeline.actions if a.action == "go") if timeline.actions else None
    if level == 0:
        served = sum(sum(a.served_per_s) for a in timeline.actions)
        out.append(close("requests answered", served, 0, 0, "by hand"))
        out.append(Check("nothing breaks", timeline.summary.holds, str(timeline.summary.holds),
                         "True", "by hand"))  # fmt: skip
        return out
    assert action is not None
    p.runs = [_play(p, 1000 * n + int(100 * level)) for n in range(runs)]
    size = load.lasts / _BUCKETS
    step = load.lasts / len(timeline.times_s)
    # What came in, against the area under the curve.
    area = statistics.fmean(load.rate((n + 0.5) / 20_000 * load.lasts) for n in range(20_000))
    found = statistics.fmean(action.offered_per_s)
    out.append(within("requests that come in", found, p.base * area, 0.005, "by hand"))
    ends = max(p.busy(load.lasts * n / 2000) for n in range(2000))
    if load.job is None and load.half is None and load.cold is None:
        out.append(within("busiest moment", ends, level, 0.005, "by hand"))
    failed = timeline.summary.failed / timeline.summary.requests
    if p.runs:
        lost = statistics.fmean(r.failed / r.offered for r in p.runs)
        out.append(close("share that fails", failed, lost, max(0.02, 0.05 * lost), "simulator"))
    if ends <= _BUSY and load.cold is None:
        out.append(Check("nothing breaks", timeline.summary.holds,
                         str(timeline.summary.first_problem), "None", "by hand"))  # fmt: skip
    if ends > 1.2:
        broken = [f.address for f in timeline.findings if f.severity == "breaks" and f.address]
        named = broken[0] if broken else "nothing"
        first = "aws_instance.db" if load.cold is not None else "aws_instance.api"
        out.append(Check("what breaks first", named.startswith(first), named, first, "by hand"))
    if p.runs:
        out += _times(p, timeline.times_s, step, size, action, ends)
    return out


def _times(
    p: Played, times: list[float], step: float, size: float, action: Any, ends: float
) -> list[Check]:
    """Compare the response times: quiet, busy, overloaded and after it."""
    out: list[Check] = []
    seen = [[[0.0] * 0 for _ in range(_BUCKETS)] for _ in p.runs]
    for run, buckets in zip(p.runs, seen, strict=True):
        for born, took, kind in zip(run.started, run.times, run.kinds, strict=True):
            if kind == 0 and (n := int(born / size)) < _BUCKETS:
                buckets[n].append(took)
    means = [[statistics.fmean(b) if b else 0.0 for b in run] for run in seen]
    played = [statistics.fmean(run[n] for run in means) for n in range(_BUCKETS)]

    def of(series: list[float], n: int) -> float:
        inside = [i for i, t in enumerate(times) if t < (n + 1) * size and t + step > n * size]
        weights = [action.served_per_s[i] + 1e-9 for i in inside]
        return average([series[i] / 1000 for i in inside], weights)

    model = [of(action.mean_ms, n) for n in range(_BUCKETS)]
    quiet = _quiet(p, size)
    if quiet:
        weight = [p.busy((n + 0.5) * size) for n in quiet]
        each = [average([run[n] for n in quiet], weight) for run in means]
        chance = 2 * statistics.stdev(each) / math.sqrt(len(each)) if len(each) > 1 else 0.0
        wanted = statistics.fmean(each)
        out.append(within("average response up to 90%", average([model[n] for n in quiet], weight),
                          wanted, _LIMIT, "simulator", _LIMIT * wanted + chance))  # fmt: skip
        tails = [
            average([sorted(run[n])[int(0.95 * len(run[n]))] if run[n] else 0.0 for n in quiet],
                    weight)
            for run in seen
        ]  # fmt: skip
        chance = 2 * statistics.stdev(tails) / math.sqrt(len(tails)) if len(tails) > 1 else 0.0
        wanted = statistics.fmean(tails)
        out.append(within("95th percentile up to 90%",
                          average([of(action.p95_ms, n) for n in quiet], weight), wanted, _LIMIT,
                          "simulator", _LIMIT * wanted + chance))  # fmt: skip
    if ends > 1.2:
        # Averages of three neighbours, so that one slow request is not the worst moment.
        worst = max(_smooth(played))
        noise = 2 * statistics.stdev(max(_smooth(run)) for run in means) / math.sqrt(len(means))
        out.append(within("worst average", max(_smooth(model)), worst, _LIMIT, "simulator",
                          _LIMIT * worst + noise))  # fmt: skip
        normal = 0.3 * worst

        def clear(run: list[float]) -> float:
            late = [n for n, mean in enumerate(run) if mean > normal]
            return (late[-1] + 1) * size if late else 0.0

        backs = [clear(run) for run in means]
        back = statistics.fmean(backs)
        noise = 2 * statistics.stdev(backs) / math.sqrt(len(backs))
        out.append(close("back to normal, s", clear(model), back, 1.01 * size + noise,
                         "simulator"))  # fmt: skip
    elif ends > 0.88:
        out += _range(p, times, action, load=p.load)
    return out


def _smooth(values: list[float]) -> list[float]:
    return [statistics.fmean(values[max(n - 1, 0) : n + 2]) for n in range(len(values))]


def _range(p: Played, times: list[float], action: Any, load: Load) -> list[Check]:
    """Count the measurements of ten minutes, the length the range is for, that are inside it."""
    window = 600.0
    near = [n for n in range(int(load.lasts / window))
            if min(p.busy((n + k / 4) * window) for k in range(5)) > 0.85]  # fmt: skip
    if load.cold is not None:
        near = []
    inside: list[bool] = []
    for run in p.runs:
        for n in near:
            took = sorted(
                t for s, t, k in zip(run.started, run.times, run.kinds, strict=True)
                if k == 0 and n * window <= s < (n + 1) * window
            )  # fmt: skip
            here = [i for i, t in enumerate(times) if n * window <= t < (n + 1) * window]
            if len(took) < 20 or not here or action.p95_low_ms is None:
                continue
            low = statistics.fmean(action.p95_low_ms[i] for i in here) / 1000
            high = statistics.fmean(action.p95_high_ms[i] for i in here) / 1000
            inside.append(low <= took[int(0.95 * len(took))] <= high)
    if len(inside) < 10:
        return []
    share = statistics.fmean(inside)
    return [Check("ten-minute measurements inside the range", share >= 0.8 - 1 / len(inside),
                  f"{share:.0%} of {len(inside)}", "80% or more", "simulator")]  # fmt: skip


def cases(requests: int = 40_000, runs: int = 4) -> list[Case]:
    """Return the 72 combinations; with no ``runs`` only what is known by hand is compared."""
    out: list[Case] = []
    for load in loads():
        for level in LEVELS:
            name = f"{load.name}, {level:.0%}" if level else f"{load.name}, no load"
            expected = "by hand" if not level else "simulator, by hand"
            # Before the cache is emptied few requests reach the database: play more of them.
            times = 3 * runs if load.cold is not None else runs
            out.append(Case(name, expected, partial(check, load, level, requests, times)))
    return out
