"""Shapes of systems as people run them, each described twice.

:func:`draw` picks a random system of a shape. ``play`` runs it request by request in
:mod:`support.shape_simulator`; ``definitions`` and ``resources`` describe the same system to
Stackweight, with nothing but what its owner would know: times measured with nobody else there,
sizes, limits, a hit rate.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import yaml

from stackweight.models.resource import Resource
from support.estimating import resource
from support.shape_simulator import Cache, Counted, Cpu, Places, Program, World

type Player = Callable[[World, float, Counted, float], dict[str, Callable[[], float]]]
"""Sets a system up: the world, requests a second, where to count, until when. It returns what
each limit has had in use so far, over what it could."""


@dataclass
class Shape:
    """One system.

    Attributes:
        kind: The shape.
        full: Requests per second its owner would expect at most, to choose loads around.
        setup: Builds it in a simulator.
        definitions: The definition document at a rate.
        resources: The stack.
        limits: What the simulator's limits are called in Stackweight: address and limit.
        known: What was drawn, to look into a case.
    """

    kind: str
    full: float
    setup: Player
    definitions: Callable[[float], dict[str, Any]]
    resources: list[Resource]
    limits: dict[str, tuple[str, str]]
    known: dict[str, Any] = field(default_factory=dict)
    kinds: tuple[str, ...] = ("go",)
    """The action of each kind of request the simulator counts."""
    measured: dict[str, float] = field(default_factory=dict)
    """Use of the limits at the load in question, as its owner reads it off the metrics."""

    def text(self, rate: float) -> str:
        """Return the definition file at ``rate`` requests a second."""
        return yaml.safe_dump(self.definitions(rate), sort_keys=False)

    def play(self, rate: float, requests: int, seed: int, warm: float = 0.15) -> Counted:
        """Play ``requests`` requests, after a warm-up that is thrown away."""
        world = World(seed)
        lasts = requests / rate
        counted = Counted(begun=warm * lasts, seconds=lasts)
        until = counted.begun + lasts
        used = self.setup(world, rate, counted, until)
        world.run(counted.begun)
        before = {name: read() for name, read in used.items()}
        world.run(until)
        counted.use = {name: (read() - before[name]) / lasts for name, read in used.items()}
        return counted


def machines_named(name: str, count: int) -> list[Resource]:
    return [
        resource(f"aws_instance.{name}[{i}]", "aws_instance", {"instance_type": "x9.fictional"})
        for i in range(count)
    ]


def document(actions: dict[str, Any], runtime: list[dict[str, Any]], **more: Any) -> dict[str, Any]:
    """Return a definition document."""
    return {
        "version": 1,
        "drivers": {},
        "services": {"other": {"kind": "api"}},
        "actions": actions,
        "runtime": runtime,
        "clients": {"waits": 0.5, "timeout": "1h"},
        **more,
    }


def milliseconds(seconds: float) -> str:
    return f"{seconds * 1000:.6f}ms"


def _cpu(seconds: float, at: str | None = None, **more: Any) -> dict[str, Any]:
    step: dict[str, Any] = {"do": "compute", "time": milliseconds(seconds), **more}
    return step if at is None else {**step, "to": f"aws_instance.{at}"}


def _call(seconds: float, **more: Any) -> dict[str, Any]:
    step = {"do": "call", "to": "service.other", "wait": milliseconds(seconds)}
    return {**step, "send": 1, "receive": 1, **more}


def _all(cpus: list[Cpu], cores: float) -> Callable[[], float]:
    return lambda: sum(c.spent_now() for c in cpus) / (cores * len(cpus))


def _taken(places: list[Places]) -> Callable[[], float]:
    return lambda: sum(p.busy() for p in places) / sum(p.count for p in places)


CPU = "cpu_ms_per_s"


def _miss_ratio(
    rng: random.Random, front: float, behind: float, of: tuple[int, float, int, float]
) -> tuple[float, Callable[[float], float]]:
    """Return the most requests a second a cached database keeps up with, and the miss ratio at a
    rate. Its owner reads the second off the cache's own metrics.
    """
    seed = rng.randrange(1 << 30)

    def ratio(rate: float) -> float:
        trial = Cache(World(seed), *of)
        for n in range(16_000):
            trial.world.now = n / rate
            if n == 6000:
                trial.asked = trial.missed = 0
            if not trial.get(key := trial.key()):
                trial.put(key)
        return max(trial.missed / trial.asked, 0.002)

    most = front
    for _ in range(4):  # more requests keep more keys alive, so the ratio falls with the rate
        most = min(front, behind / ratio(most))
    return most, ratio


def cache(rng: random.Random) -> Shape:
    """Servers that ask a cache first and a database when it has nothing."""
    machines, cores, db_cores = rng.randint(1, 4), rng.choice([1, 2, 4]), rng.choice([1, 2, 4])
    work, look = rng.uniform(0.001, 0.008), rng.uniform(0.0004, 0.002)
    query = rng.uniform(0.003, 0.03)
    keys, skew = rng.choice([500, 2000, 8000]), rng.uniform(0.7, 1.1)
    room, lives = int(keys * rng.uniform(0.1, 0.8)), rng.uniform(20, 300)
    most, miss = _miss_ratio(
        rng, machines * cores / work, db_cores / query, (keys, skew, room, lives)
    )

    def setup(
        world: World, rate: float, counted: Counted, until: float
    ) -> dict[str, Callable[[], float]]:
        api = [Cpu(world, cores) for _ in range(machines)]
        db = Cpu(world, db_cores)
        store = Cache(world, keys, skew, room, lives)
        # The cache is warm: what comes after a flush is another question.
        for n in range(20_000, 0, -1):
            world.now = -n / rate
            if not store.get(key := store.key()):
                store.put(key)
        world.now = 0.0

        def request() -> Program:
            born = world.now
            yield world.random.choice(api).work(world.draw(work, 1))
            yield world.sleep(world.draw(look, 0.5))
            if not store.get(key := store.key()):
                yield db.work(world.draw(query, 1))
                store.put(key)
            counted.answered(born, world.now)

        world.arrivals(lambda _: rate, rate, until, lambda: world.start(request()))
        return {"api": _all(api, cores), "db": _all([db], db_cores)}

    counted: dict[str, float] = {}

    def definitions(rate: float) -> dict[str, Any]:
        # The database's use says how often it was asked: what is asked for again before the first
        # answer is stored misses too.
        asked = counted["db"] * db_cores / query / rate if counted else miss(rate)
        steps = [_cpu(work), _call(look), _cpu(query, "db", share=min(asked, 1), on_miss=True)]
        return document(
            {"read": {"rate": str(rate), "request": {"at": "aws_instance.api", "steps": steps}}},
            [
                {"target": "aws_instance.api", "vcpus": cores, "order": "shared"},
                {"target": "aws_instance.db", "vcpus": db_cores, "order": "shared"},
            ],
        )

    return Shape(
        "web, cache and database",
        most,
        setup,
        definitions,
        machines_named("api", machines) + machines_named("db", 1),
        {"api": ("aws_instance.api", CPU), "db": ("aws_instance.db", CPU)},
        {"machines": machines, "cores": cores, "db": db_cores, "work": work,
         "query": query, "miss": miss(most)},
        ("read",),
        measured=counted,
    )  # fmt: skip


def pool(rng: random.Random) -> Shape:
    """Servers with a limit on requests at once and a connection pool before a database."""
    machines, cores, db_cores = rng.randint(1, 4), rng.choice([1, 2, 4]), rng.choice([2, 4, 8])
    work, query = rng.uniform(0.001, 0.01), rng.uniform(0.002, 0.02)
    wait = rng.uniform(0.0, 0.03)
    connections = rng.randint(2, 12)
    workers = rng.choice([connections + 2, connections * 3, 64])

    def setup(
        world: World, rate: float, counted: Counted, until: float
    ) -> dict[str, Callable[[], float]]:
        api = [Cpu(world, cores) for _ in range(machines)]
        doors = [Places(world, workers, 400) for _ in range(machines)]
        pools = [Places(world, connections) for _ in range(machines)]
        db = Cpu(world, db_cores)

        def request() -> Program:
            born = world.now
            m = world.random.randrange(machines)
            if not (yield doors[m].ask()):
                counted.failed += 1
                return
            yield api[m].work(world.draw(work, 1))
            yield world.sleep(world.draw(wait, 0.5))
            yield pools[m].ask()
            yield db.work(world.draw(query, 1))
            pools[m].leave()
            doors[m].leave()
            counted.answered(born, world.now)

        world.arrivals(lambda _: rate, rate, until, lambda: world.start(request()))
        return {
            "api": _all(api, cores),
            "db": _all([db], db_cores),
            "pool": _taken(pools),
            "workers": _taken(doors),
        }

    def definitions(rate: float) -> dict[str, Any]:
        steps = [_cpu(work), _call(wait), _cpu(query, "db")]
        to_db = [{"to": "aws_instance.db", "per_instance": connections}]
        return document(
            {"go": {"rate": str(rate), "request": {"at": "aws_instance.api", "steps": steps}}},
            [
                {
                    "target": "aws_instance.api",
                    "vcpus": cores,
                    "order": "shared",
                    "concurrency": workers,
                    "connections": to_db,
                },
                {"target": "aws_instance.db", "vcpus": db_cores, "order": "shared"},
            ],
        )

    held = work + wait + query
    return Shape(
        "connection pool before a database",
        min(
            machines * cores / work,
            db_cores / query,
            machines * connections / query,
            machines * workers / held,
        ),
        setup,
        definitions,
        machines_named("api", machines) + machines_named("db", 1),
        {
            "api": ("aws_instance.api", CPU),
            "db": ("aws_instance.db", CPU),
            "pool": ("aws_instance.api", "pool_connections"),
            "workers": ("aws_instance.api", "concurrency"),
        },
        {"machines": machines, "cores": cores, "db": db_cores, "work": work, "query": query,
         "wait": wait, "connections": connections, "workers": workers},
    )  # fmt: skip


def fan_out(rng: random.Random) -> Shape:
    """A page that asks several services side by side and waits for the slowest."""
    machines, cores = rng.randint(1, 3), rng.choice([2, 4])
    work = rng.uniform(0.001, 0.008)
    calls = rng.randint(2, 8)
    waits = [rng.uniform(0.005, 0.06) for _ in range(calls)]
    backend = rng.random() < 0.6
    copies, own_cores = rng.randint(1, 3), rng.choice([1, 2])
    each = rng.uniform(0.002, 0.012)

    def setup(
        world: World, rate: float, counted: Counted, until: float
    ) -> dict[str, Callable[[], float]]:
        api = [Cpu(world, cores) for _ in range(machines)]
        service = [Cpu(world, own_cores) for _ in range(copies)]

        def ask(n: int) -> Program:
            if n == 0 and backend:
                yield world.random.choice(service).work(world.draw(each, 1))
            else:
                yield world.sleep(world.draw(waits[n], 0.5))

        def request() -> Program:
            born = world.now
            yield world.random.choice(api).work(world.draw(work, 1))
            yield world.side_by_side(ask(n) for n in range(calls))
            counted.answered(born, world.now)

        world.arrivals(lambda _: rate, rate, until, lambda: world.start(request()))
        return {"api": _all(api, cores), "svc": _all(service, own_cores)}

    def definitions(rate: float) -> dict[str, Any]:
        steps = [_cpu(work)]
        for n in range(calls):
            step = _cpu(each, "svc") if n == 0 and backend else _call(waits[n])
            steps.append({**step, "alongside": True} if n else step)
        runtime = [{"target": "aws_instance.api", "vcpus": cores, "order": "shared"}]
        if backend:
            runtime.append({"target": "aws_instance.svc", "vcpus": own_cores, "order": "shared"})
        return document(
            {"go": {"rate": str(rate), "request": {"at": "aws_instance.api", "steps": steps}}},
            runtime,
        )

    most = machines * cores / work
    return Shape(
        "calls side by side",
        min(most, copies * own_cores / each) if backend else most,
        setup,
        definitions,
        machines_named("api", machines) + (machines_named("svc", copies) if backend else []),
        {"api": ("aws_instance.api", CPU), "svc": ("aws_instance.svc", CPU)},
        {"machines": machines, "cores": cores, "work": work, "waits": waits, "backend": backend,
         "copies": copies, "own": own_cores, "each": each},
    )  # fmt: skip


def functions(rng: random.Random) -> Shape:
    """Functions with a limit on how many run at once, which start cold."""
    limit = rng.choice([5, 10, 20, 50, 100])
    work, wait = rng.uniform(0.01, 0.1), rng.uniform(0.1, 0.4)
    cold, keeps = rng.uniform(0.2, 1.5), 600.0

    def setup(
        world: World, rate: float, counted: Counted, until: float
    ) -> dict[str, Callable[[], float]]:
        idle: list[float] = []
        state = {"running": 0, "taken": 0.0, "since": 0.0}

        def note(change: int) -> None:
            state["taken"] += state["running"] * (world.now - state["since"])
            state["since"] = world.now
            state["running"] += change

        def request() -> Program:
            born = world.now
            if born >= counted.begun:
                counted.offered += 1
            if state["running"] >= limit:
                counted.failed += born >= counted.begun
                return
            note(1)
            while idle and idle[0] < world.now - keeps:
                idle.pop(0)
            if idle:
                idle.pop()
            else:
                yield world.sleep(cold)
            yield world.sleep(world.draw(work, 1) + world.draw(wait, 0.5))
            note(-1)
            idle.append(world.now)
            counted.answered(born, world.now)

        def taken() -> float:
            note(0)
            return state["taken"] / limit

        world.arrivals(lambda _: rate, rate, until, lambda: world.start(request()))
        return {"runs": taken}

    def definitions(rate: float) -> dict[str, Any]:
        at = "aws_lambda_function.f"
        return document(
            {"go": {"rate": str(rate), "request": {"at": at, "steps": [_cpu(work), _call(wait)]}}},
            [{"target": at, "cold_start": milliseconds(cold)}],
        )

    function = resource(
        "aws_lambda_function.f",
        attrs={"reserved_concurrent_executions": limit, "memory_size": 1024},
    )
    return Shape(
        "functions",
        limit / (work + wait),
        setup,
        definitions,
        [function],
        {"runs": ("aws_lambda_function.f", "concurrency")},
        {"limit": limit, "work": work, "wait": wait, "cold": cold},
    )


def pods(rng: random.Random) -> Shape:
    """Containers with a CPU limit, which the kernel enforces in slices of 100 ms."""
    count, limit = rng.randint(1, 6), rng.choice([0.25, 0.5, 1.0, 1.5, 2.0])
    node = 4
    work, wait = rng.uniform(0.002, 0.04), rng.uniform(0.0, 0.05)
    cv = rng.choice([0.5, 1.0])

    def setup(
        world: World, rate: float, counted: Counted, until: float
    ) -> dict[str, Callable[[], float]]:
        cpus = [Cpu(world, node, limit * 0.1) for _ in range(count)]

        def request() -> Program:
            born = world.now
            yield world.random.choice(cpus).work(world.draw(work, cv))
            yield world.sleep(world.draw(wait, 0.5))
            counted.answered(born, world.now)

        world.arrivals(lambda _: rate, rate, until, lambda: world.start(request()))
        return {"pods": _all(cpus, limit)}

    at = "kubernetes_deployment.web"
    attrs = {
        "replicas": count,
        "pod_cpu_limit": limit,
        "pod_cpu_request": limit,
        "pod_memory_limit_gib": 1,
    }

    def definitions(rate: float) -> dict[str, Any]:
        return document(
            {
                "go": {
                    "rate": str(rate),
                    "request": {"at": at, "steps": [_cpu(work), _call(wait)]},
                }
            },
            [{"target": at, "variability": cv, "order": "shared"}],
        )

    return Shape(
        "pods with a CPU limit",
        count * limit / work,
        setup,
        definitions,
        [resource(at, attrs=attrs)],
        {"pods": (at, CPU)},
        {"pods": count, "limit": limit, "work": work, "wait": wait, "cv": cv},
    )


def loops(rng: random.Random) -> Shape:
    """Event loops with a CPU limit: each does one piece of work at a time and waits for others."""
    count, limit = rng.randint(1, 6), rng.choice([0.1, 0.2, 0.3, 0.5, 0.8])
    work, wait = rng.uniform(0.002, 0.03), rng.uniform(0.0, 0.05)
    cv = rng.choice([0.3, 0.5, 1.0])

    def setup(
        world: World, rate: float, counted: Counted, until: float
    ) -> dict[str, Callable[[], float]]:
        cpus = [Cpu(world, 1, limit * 0.1) for _ in range(count)]
        lines = [Places(world, 1) for _ in range(count)]

        def request() -> Program:
            born, n = world.now, world.random.randrange(count)
            yield lines[n].ask()
            yield cpus[n].work(world.draw(work, cv))
            lines[n].leave()
            yield world.sleep(world.draw(wait, 0.5))
            counted.answered(born, world.now)

        world.arrivals(lambda _: rate, rate, until, lambda: world.start(request()))
        return {"pods": _all(cpus, limit)}

    at = "kubernetes_deployment.web"
    attrs = {
        "replicas": count,
        "pod_cpu_limit": limit,
        "pod_cpu_request": limit,
        "pod_memory_limit_gib": 1,
    }

    def definitions(rate: float) -> dict[str, Any]:
        return document(
            {
                "go": {
                    "rate": str(rate),
                    "request": {"at": at, "steps": [_cpu(work), _call(wait)]},
                }
            },
            [{"target": at, "variability": cv, "order": "in_order"}],
        )

    return Shape(
        "event loops with a CPU limit",
        count * limit / work,
        setup,
        definitions,
        [resource(at, attrs=attrs)],
        {"pods": (at, CPU)},
        {"pods": count, "limit": limit, "work": work, "wait": wait, "cv": cv},
    )


def replicas(rng: random.Random) -> Shape:
    """A database with copies that serve reads and repeat every write a little later."""
    machines, cores, db_cores = rng.randint(2, 4), 4, rng.choice([1, 2, 4])
    copies = rng.randint(1, 4)
    work, read, write = (rng.uniform(0.0005, 0.002), rng.uniform(0.002, 0.012),
                         rng.uniform(0.003, 0.015))  # fmt: skip
    writes, fresh = rng.uniform(0.02, 0.3), rng.uniform(0.0, 0.2)
    replay = rng.uniform(0.3, 1.0)

    def setup(
        world: World, rate: float, counted: Counted, until: float
    ) -> dict[str, Callable[[], float]]:
        api = [Cpu(world, cores) for _ in range(machines)]
        first = Cpu(world, db_cores)
        others = [Cpu(world, db_cores) for _ in range(copies)]

        def repeat(cpu: Cpu) -> Program:
            yield cpu.work(world.draw(write * replay, 1))

        def request() -> Program:
            born = world.now
            kind = int(world.random.random() < writes)
            yield world.random.choice(api).work(world.draw(work, 1))
            if kind:
                yield first.work(world.draw(write, 1))
                for cpu in others:
                    world.start(repeat(cpu))
            elif world.random.random() < fresh:
                yield first.work(world.draw(read, 1))
            else:
                yield world.random.choice(others).work(world.draw(read, 1))
            counted.answered(born, world.now, kind)

        world.arrivals(lambda _: rate, rate, until, lambda: world.start(request()))
        return {
            "api": _all(api, cores),
            "first": _all([first], db_cores),
            "copies": _all(others, db_cores),
        }

    def definitions(rate: float) -> dict[str, Any]:
        at = {"at": "aws_instance.api"}
        reads = [
            _cpu(work),
            _cpu(read, "first", share=fresh),
            _cpu(read, "copy", share=1 - fresh),
        ]
        return document(
            {
                "read": {"rate": str(rate * (1 - writes)), "request": {**at, "steps": reads}},
                "write": {
                    "rate": str(rate * writes),
                    "request": {**at, "steps": [_cpu(work), _cpu(write, "first")]},
                },
                "replay": {
                    "rate": str(rate * writes * copies),
                    "runs_on": "aws_instance.copy",
                    "request": {"steps": [_cpu(write * replay)]},
                },
            },
            [
                {"target": f"aws_instance.{name}", "vcpus": size, "order": "shared"}
                for name, size in (("api", cores), ("first", db_cores), ("copy", db_cores))
            ],
        )

    on_first = writes * write + (1 - writes) * fresh * read
    on_copy = writes * write * replay + (1 - writes) * (1 - fresh) * read / copies
    return Shape(
        "database with read copies",
        min(machines * cores / work, db_cores / on_first, db_cores / on_copy),
        setup,
        definitions,
        [*machines_named("api", machines), *machines_named("first", 1),
         *machines_named("copy", copies)],
        {
            "api": ("aws_instance.api", CPU),
            "first": ("aws_instance.first", CPU),
            "copies": ("aws_instance.copy", CPU),
        },
        {"copies": copies, "db": db_cores, "read": read, "write": write, "writes": writes,
         "fresh": fresh, "replay": replay},
        ("read", "write"),
    )  # fmt: skip


def mixed(rng: random.Random) -> Shape:
    """Many quick requests and, once in a while, one that takes a hundred times as long."""
    machines, cores = rng.randint(1, 4), rng.choice([1, 2, 4])
    quick, rare = rng.uniform(0.002, 0.01), rng.uniform(0.002, 0.02)
    heavy = quick * rng.uniform(20, 100)
    shared = rng.random() < 0.7
    wait = rng.uniform(0.0, 0.02)

    def setup(
        world: World, rate: float, counted: Counted, until: float
    ) -> dict[str, Callable[[], float]]:
        api = [Cpu(world, cores) for _ in range(machines)]
        lines = [Places(world, cores) for _ in range(machines)]

        def request() -> Program:
            born = world.now
            kind = int(world.random.random() < rare)
            m = world.random.randrange(machines)
            if not shared:
                yield lines[m].ask()
            yield api[m].work(world.draw(heavy if kind else quick, 0.5))
            if not shared:
                lines[m].leave()
            yield world.sleep(world.draw(wait, 0.5))
            counted.answered(born, world.now, kind)

        world.arrivals(lambda _: rate, rate, until, lambda: world.start(request()))
        return {"api": _all(api, cores)}

    def definitions(rate: float) -> dict[str, Any]:
        order = "shared" if shared else "in_order"
        return document(
            {
                name: {
                    "rate": str(rate * share),
                    "request": {"at": "aws_instance.api", "steps": [_cpu(time), _call(wait)]},
                }
                for name, share, time in (("quick", 1 - rare, quick), ("heavy", rare, heavy))
            },
            [{"target": "aws_instance.api", "vcpus": cores, "order": order, "variability": 0.5}],
        )

    return Shape(
        "rare heavy requests",
        machines * cores / (quick * (1 - rare) + heavy * rare),
        setup,
        definitions,
        machines_named("api", machines),
        {"api": ("aws_instance.api", CPU)},
        {"machines": machines, "cores": cores, "quick": quick, "heavy": heavy,
         "rare": rare,
         "shared": shared},
        ("quick", "heavy"),
    )  # fmt: skip


def workers(rng: random.Random) -> Shape:
    """Workers that take messages in batches; some messages fail until they are given up."""
    count, batch = rng.randint(2, 12), rng.choice([1, 1, 5, 10])
    work, wait = rng.uniform(0.005, 0.05), rng.uniform(0.0, 0.1)
    poison, tries = rng.choice([0.0, 0.005, 0.02]), rng.choice([3, 5])
    slow = rng.choice([0.0, 0.01])
    hidden = 10 * batch * (work + wait)

    def setup(
        world: World, rate: float, counted: Counted, until: float
    ) -> dict[str, Callable[[], float]]:
        waiting: list[tuple[float, int, bool]] = []
        free: list[Callable[[], None]] = []
        busy = Places(world, count)

        def put(message: tuple[float, int, bool]) -> None:
            waiting.append(message)
            if free:
                world.start(run(free.pop()))

        def run(_: Callable[[], None]) -> Program:
            yield busy.ask()
            while waiting:
                taken = waiting[:batch]
                del waiting[:batch]
                for born, tried, bad in taken:
                    long = 10 if slow and world.random.random() < slow else 1
                    yield world.sleep(long * (world.draw(work, 1) + world.draw(wait, 0.5)))
                    if not bad:
                        counted.answered(born, world.now)
                    elif tried + 1 < tries:
                        # Nobody deletes it, so the queue shows it again after a while.
                        again = (born, tried + 1, bad)
                        world.at(world.now + hidden, lambda m=again: put(m))
                    else:
                        counted.failed += 1
            busy.leave()
            free.append(lambda: None)

        free.extend([lambda: None] * count)
        world.arrivals(
            lambda _: rate,
            rate,
            until,
            lambda: put((world.now, 0, world.random.random() < poison)),
        )
        return {"workers": _taken([busy])}

    more = (1 + 9 * slow) * (1 + poison * (tries - 1))

    def definitions(rate: float) -> dict[str, Any]:
        steps = [
            {"do": "queue_message", "to": "aws_sqs_queue.q", "times": 0, "wait": "0ms"},
            _cpu(work),
            _call(wait),
        ]
        # Failed messages come back, and slow ones take ten times as long.
        spread = (1 + 99 * slow) / (1 + 9 * slow) ** 2 * 2 - 1
        return document(
            {
                "go": {
                    "rate": str(rate * (1 + poison * (tries - 1))),
                    "runs_on": "aws_instance.w",
                    "request": {
                        "steps": [
                            steps[0],
                            _cpu(work * (1 + 9 * slow)),
                            _call(wait * (1 + 9 * slow)),
                        ]
                    },
                }
            },
            [
                {
                    "target": "aws_instance.w",
                    "vcpus": count,
                    "concurrency": count,
                    "batch": batch,
                    "variability": round(math.sqrt(spread), 3),
                }
            ],
        )

    return Shape(
        "queue with workers",
        count / ((work + wait) * more),
        setup,
        definitions,
        [*machines_named("w", 1), resource("aws_sqs_queue.q")],
        {"workers": ("aws_instance.w", "concurrency")},
        {"count": count, "batch": batch, "work": work, "wait": wait, "poison": poison,
         "tries": tries,
         "slow": slow},
    )  # fmt: skip


def limited(rng: random.Random) -> Shape:
    """A table that refuses what is over its rate, and clients that wait longer each time."""
    rate_limit = rng.choice([20, 50, 100, 200])
    retries = rng.randint(0, 4)
    first_wait = rng.uniform(0.05, 0.4)
    work, answer = rng.uniform(0.001, 0.004), rng.uniform(0.002, 0.01)

    def setup(
        world: World, rate: float, counted: Counted, until: float
    ) -> dict[str, Callable[[], float]]:
        api = [Cpu(world, 4) for _ in range(2)]
        # What the table saves for a burst is gone after minutes of overload; before that the
        # load was at the limit, so it starts with nothing saved.
        state = {"tokens": 0.0, "at": 0.0, "used": 0.0}
        most = 300.0 * rate_limit

        def request() -> Program:
            born = world.now
            mine = born >= counted.begun
            counted.offered += mine
            for n in range(retries + 1):
                counted.attempts += mine
                yield world.random.choice(api).work(world.draw(work, 1))
                gained = (world.now - state["at"]) * rate_limit
                state["tokens"], state["at"] = min(most, state["tokens"] + gained), world.now
                if state["tokens"] >= 1:
                    state["tokens"] -= 1
                    state["used"] += 1
                    yield world.sleep(world.draw(answer, 0.5))
                    counted.answered(born, world.now)
                    return
                if n < retries:
                    yield world.sleep(world.random.uniform(0, first_wait * 2**n))
            counted.failed += mine

        world.arrivals(lambda _: rate, rate, until, lambda: world.start(request()))
        return {"table": lambda: state["used"] / rate_limit, "api": _all(api, 4)}

    def definitions(rate: float) -> dict[str, Any]:
        steps = [
            _cpu(work),
            {
                "do": "db_write",
                "to": "aws_dynamodb_table.t",
                "wait": milliseconds(answer),
                "send": 100,
            },
        ]
        return document(
            {"go": {"rate": str(rate), "request": {"at": "aws_instance.api", "steps": steps}}},
            [{"target": "aws_instance.api", "vcpus": 4, "order": "shared"}],
            clients={"waits": 0.5, "timeout": "1h", "retries": retries},
        )

    table = resource(
        "aws_dynamodb_table.t",
        attrs={"billing_mode": "PROVISIONED", "read_capacity": 5, "write_capacity": rate_limit},
    )
    return Shape(
        "rate limit and retries",
        float(rate_limit),
        setup,
        definitions,
        [*machines_named("api", 2), table],
        {"table": ("aws_dynamodb_table.t", "db_write_per_s"), "api": ("aws_instance.api", CPU)},
        {"limit": rate_limit, "retries": retries, "first_wait": first_wait, "work": work},
    )


SHAPES: dict[str, Callable[[random.Random], Shape]] = {
    "cache": cache,
    "workers": workers,
    "pool": pool,
    "fan_out": fan_out,
    "functions": functions,
    "pods": pods,
    "loops": loops,
    "replicas": replicas,
    "limited": limited,
    "mixed": mixed,
}


def draw(kind: str, seed: int) -> Shape:
    """Return the random system of a shape that belongs to ``seed``."""
    return SHAPES[kind](random.Random(f"{kind} {seed}"))
