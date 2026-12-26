"""Systems whose load jumps, each described twice.

As :mod:`support.shapes`, for what happens over time: a group that grows when its metric comes in,
pods behind a horizontal autoscaler, workers that follow the length of a queue, a cache that is
emptied while its database is busy.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import yaml

from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from support.estimating import resource
from support.scenarios import make_stack
from support.shape_simulator import Cache, Counted, Cpu, Places, Program, World
from support.shapes import document, machines_named, milliseconds

type Player = Callable[[World, Callable[[float], float], float, Counted], None]


@dataclass
class Spike:
    """One system under a load that rises, stays and falls.

    Attributes:
        kind: The shape.
        usual: Requests per second before and after.
        top: Requests per second at the top.
        at: When it starts to rise, in seconds.
        rise: How long it rises, and falls.
        hold: How long it stays.
        lasts: Seconds played.
        setup: Builds it in a simulator.
        definition: The definition document.
        resources: The stack.
        pool: The address whose instances are followed.
        cold: When its cache is emptied and how long it takes to fill.
        known: What was drawn.
        code: The stack as code, where resources by themselves don't say how they hang together.
        nodes: The address whose machines are followed too.
    """

    kind: str
    usual: float
    top: float
    at: float
    rise: float
    hold: float
    lasts: float
    setup: Player
    definition: dict[str, Any]
    resources: list[Resource]
    pool: str
    cold: dict[str, Any] | None = None
    known: dict[str, Any] = field(default_factory=dict)
    code: ParsedStack | None = None
    nodes: str = ""

    @property
    def stack(self) -> ParsedStack:
        """The stack."""
        return self.code if self.code is not None else make_stack(self.resources)

    def rate(self, t: float) -> float:
        """Return the requests a second at a moment."""
        up = min(1.0, max(0.0, (t - self.at) / self.rise))
        down = min(1.0, max(0.0, (t - self.at - self.rise - self.hold) / self.rise))
        return self.usual + (self.top - self.usual) * (up - down)

    def play(self, seed: int) -> Counted:
        """Play it; ``series`` holds what changed over time."""
        world = World(seed)
        counted = Counted(begun=0.0, seconds=self.lasts)
        self.setup(world, self.rate, self.lasts, counted)
        world.run(self.lasts)
        return counted

    @property
    def text(self) -> str:
        """The definition file."""
        return yaml.safe_dump(self.definition, sort_keys=False)

    @property
    def profile(self) -> dict[str, Any]:
        """The same load for Stackweight."""
        ends = self.at + self.rise + self.hold
        moments = [0.0, self.at, self.at + self.rise, ends, ends + self.rise, self.lasts]
        shape: dict[str, Any] = {
            "kind": "points",
            "points": [[t, self.rate(t) / self.usual] for t in moments],
            "duration": self.lasts,
            "step": 10,
            "repeats": False,
        }
        if self.cold is not None:
            shape["cold_cache"] = self.cold
        return shape


@dataclass
class _Scaler:
    """What an autoscaler reads and does; ``group`` for cloud groups, ``pods`` for Kubernetes."""

    world: World
    least: int
    most: int
    target: float
    period: float
    delay: float
    ready_after: float
    readings: int
    metric: Callable[[], float]
    launch: Callable[[], None]
    count: int
    pods: bool = False
    series: list[tuple[float, float]] = field(default_factory=list)
    above: int = 0
    coming: int = 0

    def begin(self) -> None:
        """Look for the first time at any moment of a period, as the load knows nothing of it."""
        self.series.append((0.0, self.count))
        self.world.at(self.world.random.random() * self.period, self.read)

    def read(self) -> None:
        value, count = self.metric(), self.count
        self.world.at(self.world.now + self.delay, lambda: self.decide(value, count))
        self.world.at(self.world.now + self.period, self.read)

    def decide(self, value: float, count: int) -> None:
        """Follow a reading of ``count`` instances.

        An alarm that stays on acts at every reading, not once for every few of them ("once per
        minute that the alarm remains in the new state", CloudWatch user guide, alarm actions).

        A HorizontalPodAutoscaler adds up the readings of the pods that had one, and takes those
        without as idle before it looks at its tolerance (GetResourceReplicas and
        calcPlainMetricReplicas in replica_calculator.go, Kubernetes 1.34).
        """
        there = self.count + self.coming
        spread_out = count / there if self.pods and value > self.target else 1.0
        over = value * spread_out > self.target * (1.1 if self.pods else 1.0)
        self.above = self.above + 1 if over else 0
        if self.above < self.readings:
            return
        wanted = math.ceil((count if self.pods else self.count) * value / self.target - 1e-9)
        if self.pods:  # at most double, or four more, every 15 seconds
            wanted = min(wanted, max(2 * there, there + 4))
        wanted = min(self.most, wanted)
        for _ in range(max(0, wanted - there)):
            self.coming += 1
            self._start()

    def _start(self) -> None:
        self.world.at(self.world.now + self.ready_after, self._join)

    def _join(self) -> None:
        self.coming -= 1
        self.count += 1
        self.launch()
        self.series.append((self.world.now, self.count))


def _servers(
    world: World,
    rate: Callable[[float], float],
    lasts: float,
    counted: Counted,
    *,
    cpu: Callable[[], Cpu],
    cores: float,
    work: float,
    waiting: int,
    scaler: _Scaler,
) -> None:
    """Machines or pods that share the requests, refuse what is too much and grow in number."""
    there = [cpu() for _ in range(scaler.count)]
    before = [0.0, 0.0]

    def metric() -> float:
        spent = sum(c.spent_now() for c in there)
        used, before[0] = spent - before[0], spent
        return 100 * used / (scaler.period * cores * len(there))

    scaler.metric, scaler.launch = metric, lambda: there.append(cpu())

    def request() -> Program:
        born = world.now
        counted.offered += 1
        chosen = world.random.choice(there)
        if len(chosen.jobs) >= waiting + max(1, round(cores)):
            counted.failed += 1
            counted.series.setdefault("failed", []).append((world.now, 1.0))
            return
        yield chosen.work(world.draw(work, 1))
        counted.answered(born, world.now)

    world.arrivals(rate, max(rate(t) for t in range(0, int(lasts), 10)), lasts,
                   lambda: world.start(request()))  # fmt: skip
    scaler.begin()
    counted.series["instances"] = scaler.series


def _jump(rng: random.Random) -> dict[str, float]:
    rise, hold = rng.uniform(30, 300), rng.uniform(1200, 1800)
    return {"at": 600.0, "rise": rise, "hold": hold, "lasts": 3600.0}


def group(rng: random.Random) -> Spike:
    """A group of machines that follows its CPU, one-minute metrics and all."""
    start, cores = rng.randint(2, 4), rng.choice([1, 2])
    work = rng.uniform(0.04, 0.15)
    usual = rng.uniform(0.3, 0.5) * start * cores / work
    times = rng.uniform(2, 5)
    target, delay = rng.choice([50, 60, 70]), rng.uniform(0, 120)
    ready, readings = rng.uniform(30, 180), rng.randint(1, 3)
    most = math.ceil(start * times * rng.uniform(0.7, 1.6))
    waiting = rng.choice([50, 200])

    def setup(world: World, rate: Callable[[float], float], lasts: float, counted: Counted) -> None:
        scaler = _Scaler(world, start, most, target, 60.0, delay, ready, readings,
                         float, lambda: None, start)  # fmt: skip
        _servers(world, rate, lasts, counted, cpu=lambda: Cpu(world, cores), cores=cores, work=work,
                 waiting=waiting, scaler=scaler)  # fmt: skip

    steps = [{"do": "compute", "time": milliseconds(work)}]
    runtime = {
        "target": "aws_instance.api",
        "vcpus": cores,
        "order": "shared",
        "queue_limit": waiting,
        "ready_after": ready,
        "scaling": {"min": start, "max": most, "target": target, "period": 60, "delay": delay,
                    "points_out": readings, "points_in": 999, "warm_up": 0, "cooldown_out": 0},
    }  # fmt: skip
    return Spike(
        "group under a spike", usual, usual * times, **_jump(rng), setup=setup,
        definition=document(
            {"go": {"rate": str(usual), "request": {"at": "aws_instance.api", "steps": steps}}},
            [runtime],
        ),
        resources=machines_named("api", start), pool="aws_instance.api",
        known={"start": start, "cores": cores, "work": work, "times": times, "target": target,
               "delay": delay, "ready": ready, "readings": readings, "most": most,
               "waiting": waiting},
    )  # fmt: skip


def autoscaled_pods(rng: random.Random) -> Spike:
    """Pods with a CPU limit behind a horizontal autoscaler that looks every 15 seconds."""
    start, limit = rng.randint(2, 6), rng.choice([0.5, 1.0, 2.0])
    work = rng.uniform(0.02, 0.08)
    usual = rng.uniform(0.3, 0.5) * start * limit / work
    times = rng.uniform(2, 6)
    target, ready = rng.choice([50, 60, 70]), rng.uniform(10, 90)
    most = math.ceil(start * times * rng.uniform(0.8, 1.8))
    waiting = rng.choice([50, 200])

    def setup(world: World, rate: Callable[[float], float], lasts: float, counted: Counted) -> None:
        # The metrics server and the kubelet behind it each look every 15 seconds.
        scaler = _Scaler(world, start, most, target, 15.0, 15.0, ready, 1, float, lambda: None,
                         start, pods=True)  # fmt: skip
        _servers(world, rate, lasts, counted, cpu=lambda: Cpu(world, 4, limit * 0.1), cores=limit,
                 work=work, waiting=waiting, scaler=scaler)  # fmt: skip

    at = "kubernetes_deployment.web"
    attrs = {"replicas": start, "pod_cpu_limit": limit, "pod_cpu_request": limit}
    steps = [{"do": "compute", "time": milliseconds(work)}]
    return Spike(
        "pods under a spike", usual, usual * times, **_jump(rng), setup=setup,
        definition=document(
            {"go": {"rate": str(usual), "request": {"at": at, "steps": steps}}},
            [{"target": at, "queue_limit": waiting, "ready_after": ready,
              "scaling": {"min": start, "max": most, "target": target}}],
        ),
        resources=[resource(at, attrs={**attrs, "pod_memory_limit_gib": 1})], pool=at,
        known={"start": start, "limit": limit, "work": work, "times": times, "target": target,
               "ready": ready, "most": most, "waiting": waiting},
    )  # fmt: skip


def backlog(rng: random.Random) -> Spike:
    """Workers that take messages one by one; more are started the longer the queue is."""
    start, work = rng.randint(1, 4), rng.uniform(0.1, 0.5)
    usual = rng.uniform(0.3, 0.6) * start / work
    times = rng.uniform(2, 6)
    target = rng.choice([20, 50, 100])
    delay, ready = rng.uniform(0, 60), rng.uniform(20, 120)
    most = math.ceil(start * times * rng.uniform(0.7, 2))

    def setup(world: World, rate: Callable[[float], float], lasts: float, counted: Counted) -> None:
        there = Places(world, start)
        scaler = _Scaler(world, start, most, target, 60.0, delay, ready, 1,
                         lambda: len(there.line) / there.count, lambda: there.add(1),
                         start)  # fmt: skip

        def message() -> Program:
            born = world.now
            counted.offered += 1
            yield there.ask()
            yield world.sleep(world.draw(work, 1))
            there.leave()
            counted.answered(born, world.now)

        world.arrivals(rate, max(rate(t) for t in range(0, int(lasts), 10)), lasts,
                       lambda: world.start(message()))  # fmt: skip
        scaler.begin()
        counted.series["instances"] = scaler.series

    jump = _jump(rng)
    jump |= {"hold": rng.uniform(300, 900), "lasts": 5400.0}
    steps = [
        {"do": "queue_message", "to": "aws_sqs_queue.q", "times": 0, "wait": "0ms"},
        {"do": "compute", "time": milliseconds(work)},
    ]
    return Spike(
        "workers that follow a queue", usual, usual * times, **jump, setup=setup,
        definition=document(
            {"go": {"rate": str(usual), "runs_on": "aws_instance.w", "request": {"steps": steps}}},
            [{"target": "aws_instance.w", "vcpus": 1, "concurrency": 1, "ready_after": ready,
              "scaling": {"min": start, "max": most, "metric": "queue", "target": target,
                          "period": 60, "delay": delay, "points_out": 1, "points_in": 999,
                          "warm_up": 0, "cooldown_out": 0}}],
        ),
        resources=[*machines_named("w", start), resource("aws_sqs_queue.q")],
        pool="aws_instance.w",
        known={"start": start, "work": work, "times": times, "target": target, "delay": delay,
               "ready": ready, "most": most},
    )  # fmt: skip


def flushed(rng: random.Random) -> Spike:
    """A cache is emptied under a steady load; the database gets every request until it fills."""
    db_cores, work, query = rng.choice([1, 2]), 0.001, rng.uniform(0.03, 0.1)
    keys, skew = rng.choice([1000, 4000, 15_000]), rng.uniform(0.6, 1.0)
    usual = rng.uniform(0.6, 2.5) * db_cores / query
    lives, room = 1e9, int(keys * rng.uniform(0.3, 0.9))
    seed = rng.randrange(1 << 30)
    connections = rng.choice([20, 60])

    def filled(trial: Cache, seconds: float, begin: float) -> float:
        trial.asked = trial.missed = 0
        for n in range(max(1, int(seconds * usual))):
            trial.world.now = begin + n / usual
            if not trial.get(key := trial.key()):
                trial.put(key)
        return trial.missed / trial.asked

    # Its owner has seen the hit rate come back after a restart on a quiet day.
    trial = Cache(World(seed), keys, skew, room, lives)
    after = [filled(trial, 10, 10.0 * n) for n in range(400)]
    miss = sum(after[-100:]) / 100
    warms = 10.0 * next(
        (n for n in range(400) if sum(after[n : n + 6]) / 6 < miss + 0.05 * (1 - miss)), 400
    )

    def setup(world: World, rate: Callable[[float], float], lasts: float, counted: Counted) -> None:
        store = Cache(world, keys, skew, room, lives)
        filled(store, 5000, -5000.0)
        world.now = 0.0
        db, pool = Cpu(world, db_cores), Places(world, connections, 400)
        api = Cpu(world, 8)

        def request() -> Program:
            born = world.now
            counted.offered += 1
            yield api.work(world.draw(work, 1))
            if not store.get(key := store.key()):
                if not (yield pool.ask()):
                    counted.failed += 1
                    return
                yield db.work(world.draw(query, 1))
                pool.leave()
                store.put(key)
            counted.answered(born, world.now)

        world.at(600.0, store.flush)
        world.arrivals(rate, usual, lasts, lambda: world.start(request()))
        counted.series["instances"] = [(0.0, 1.0)]

    steps = [
        {"do": "compute", "time": milliseconds(work)},
        {"do": "compute", "to": "aws_instance.db", "time": milliseconds(query), "share": miss,
         "on_miss": True},
    ]  # fmt: skip
    return Spike(
        "cache emptied", usual, usual, at=600.0, rise=60.0, hold=600.0, lasts=3600.0, setup=setup,
        definition=document(
            {"go": {"rate": str(usual), "request": {"at": "aws_instance.api", "steps": steps}}},
            [{"target": "aws_instance.api", "vcpus": 8, "order": "shared",
              "connections": [{"to": "aws_instance.db", "per_instance": connections}],
              "queue_limit": 400},
             {"target": "aws_instance.db", "vcpus": db_cores, "order": "shared"}],
        ),
        resources=[*machines_named("api", 1), *machines_named("db", 1)], pool="aws_instance.api",
        cold={"at": 600, "warms_in": max(warms, 10.0), "popularity": skew},
        known={"db": db_cores, "query": query, "keys": keys, "skew": skew, "miss": miss,
               "warms": warms, "load": usual * query / db_cores, "connections": connections},
    )  # fmt: skip


SPIKES: dict[str, Callable[[random.Random], Spike]] = {
    "group": group,
    "autoscaled_pods": autoscaled_pods,
    "backlog": backlog,
    "flushed": flushed,
}


def draw(kind: str, seed: int) -> Spike:
    """Return the random system of a kind that belongs to ``seed``."""
    return SPIKES[kind](random.Random(f"{kind} {seed}"))
