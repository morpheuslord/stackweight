"""Requests that pass more than one deployment, each described twice, as :mod:`support.shapes`.

- ``chain``: three deployments on two or three clouds that call each other, written as the steps of
  one request or as three actions that wait for each other (``then`` with ``wait``);
- ``between``: a cache between two services, so that only misses reach the second one, and the
  database behind it.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from typing import Any

from stackweight.models.resource import Resource
from support import shapes
from support.estimating import resource
from support.shape_simulator import Cache, Counted, Cpu, Places, Program, World
from support.shapes import (
    CPU,
    Shape,
    _all,
    _call,
    _cpu,
    _miss_ratio,
    _taken,
    document,
    machines_named,
)

API, MIDDLE = "aws_instance.api", "google_compute_instance.svc"
_STORES = ("aws_instance.db", "azurerm_linux_virtual_machine.db")


def _machines(address: str, count: int) -> list[Resource]:
    kind, _, name = address.partition(".")
    if kind == "aws_instance":
        return machines_named(name, count)
    size = {"machine_type": "x9"} if kind.startswith("google") else {"size": "x9"}
    return [resource(f"{address}[{i}]", kind, size) for i in range(count)]


def _to(address: str, seconds: float, **more: Any) -> dict[str, Any]:
    return {**_cpu(seconds), "to": address, **more}


def chain(rng: random.Random) -> Shape:
    """An API, a service in another cloud and a database that may stand in a third."""
    counts = [rng.randint(1, 3), rng.randint(1, 3), 1]
    cores = [rng.choice([1, 2, 4]), rng.choice([1, 2, 4]), rng.choice([2, 4])]
    work = [rng.uniform(0.001, 0.008), rng.uniform(0.002, 0.012), rng.uniform(0.002, 0.02)]
    links = [rng.uniform(0.005, 0.04), rng.uniform(0.001, 0.02)]
    store = rng.choice(_STORES)
    actions = rng.random() < 0.6
    full = min(n * c / w for n, c, w in zip(counts, cores, work, strict=True))
    # As many requests at once as leave room at rest, more or less.
    held = full * (sum(work) + sum(links)) / counts[0]
    door = max(2, round(held * rng.uniform(0.9, 4))) if rng.random() < 0.5 else None

    def setup(
        world: World, rate: float, counted: Counted, until: float
    ) -> dict[str, Callable[[], float]]:
        groups = [[Cpu(world, c) for _ in range(n)] for n, c in zip(counts, cores, strict=True)]
        doors = [Places(world, door or 10**9, 400) for _ in range(counts[0])]

        def request() -> Program:
            born = world.now
            m = world.random.randrange(counts[0])
            if not (yield doors[m].ask()):
                counted.failed += 1
                return
            yield groups[0][m].work(world.draw(work[0], 1))
            yield world.sleep(world.draw(links[0], 0.5))
            yield world.random.choice(groups[1]).work(world.draw(work[1], 1))
            yield world.sleep(world.draw(links[1], 0.5))
            yield groups[2][0].work(world.draw(work[2], 1))
            doors[m].leave()
            counted.answered(born, world.now)

        world.arrivals(lambda _: rate, rate, until, lambda: world.start(request()))
        used = {
            name: _all(g, c) for name, g, c in zip(("api", "svc", "db"), groups, cores, strict=True)
        }
        return {**used, "workers": _taken(doors)} if door else used

    def definitions(rate: float) -> dict[str, Any]:
        first = [_cpu(work[0]), _call(links[0])]
        if actions:
            then: dict[str, Any] = {
                "go": {
                    "rate": str(rate),
                    "request": {"at": API, "steps": first},
                    "then": [{"action": "score", "wait": True}],
                },
                "score": {
                    "runs_on": MIDDLE,
                    "request": {"steps": [_cpu(work[1]), _call(links[1])]},
                    "then": [{"action": "read", "wait": True}],
                },
                "read": {"runs_on": store, "request": {"steps": [_cpu(work[2])]}},
            }
        else:
            steps = [*first, _to(MIDDLE, work[1]), _call(links[1]), _to(store, work[2])]
            then = {"go": {"rate": str(rate), "request": {"at": API, "steps": steps}}}
        runtime: list[dict[str, Any]] = [
            {"target": a, "vcpus": c, "order": "shared"}
            for a, c in zip((API, MIDDLE, store), cores, strict=True)
        ]
        runtime[0]["queue_limit"] = 400
        if door:
            runtime[0]["concurrency"] = door
        return document(then, runtime)

    limits = {"api": (API, CPU), "svc": (MIDDLE, CPU), "db": (store, CPU)}
    if door:
        limits["workers"] = (API, "concurrency")
    places = [counts[0] * door / (sum(work) + sum(links))] if door else []
    return Shape(
        "three deployments on two clouds",
        min(full, *places) if places else full,
        setup,
        definitions,
        [r for a, n in zip((API, MIDDLE, store), counts, strict=True) for r in _machines(a, n)],
        limits,
        {"counts": counts, "cores": cores, "work": work, "links": links, "door": door,
         "written": "actions" if actions else "steps"},
    )  # fmt: skip


def between(rng: random.Random) -> Shape:
    """A front service, a cache, and behind it another service with a database."""
    counts = [rng.randint(1, 3), rng.randint(1, 3), 1]
    cores = [rng.choice([1, 2, 4]), rng.choice([1, 2]), rng.choice([1, 2, 4])]
    work = [rng.uniform(0.001, 0.006), rng.uniform(0.004, 0.03), rng.uniform(0.003, 0.03)]
    look, link = rng.uniform(0.0004, 0.002), rng.uniform(0.001, 0.02)
    keys, skew = rng.choice([500, 2000, 8000]), rng.uniform(0.7, 1.1)
    room, lives = int(keys * rng.uniform(0.1, 0.8)), rng.uniform(20, 300)
    front = counts[0] * cores[0] / work[0]
    behind = min(counts[1] * cores[1] / work[1], cores[2] / work[2])
    most, miss = _miss_ratio(rng, front, behind, (keys, skew, room, lives))
    # The first service takes only so many requests at once in half of the systems.
    held = most * (work[0] + look + miss(most) * (work[1] + link + work[2])) / counts[0]
    door = max(4, round(held * rng.uniform(1.5, 6))) if rng.random() < 0.5 else None

    def setup(
        world: World, rate: float, counted: Counted, until: float
    ) -> dict[str, Callable[[], float]]:
        groups = [[Cpu(world, c) for _ in range(n)] for n, c in zip(counts, cores, strict=True)]
        doors = [Places(world, door or 10**9, 400) for _ in range(counts[0])]
        store = Cache(world, keys, skew, room, lives)
        for n in range(20_000, 0, -1):
            world.now = -n / rate
            if not store.get(key := store.key()):
                store.put(key)
        world.now = 0.0

        def request() -> Program:
            born = world.now
            m = world.random.randrange(counts[0])
            if not (yield doors[m].ask()):
                counted.failed += 1
                return
            yield groups[0][m].work(world.draw(work[0], 1))
            yield world.sleep(world.draw(look, 0.5))
            if not store.get(key := store.key()):
                yield world.sleep(world.draw(link, 0.5))
                yield world.random.choice(groups[1]).work(world.draw(work[1], 1))
                yield groups[2][0].work(world.draw(work[2], 1))
                store.put(key)
            doors[m].leave()
            counted.answered(born, world.now)

        world.arrivals(lambda _: rate, rate, until, lambda: world.start(request()))
        used = {
            name: _all(g, c) for name, g, c in zip(("api", "svc", "db"), groups, cores, strict=True)
        }
        return {**used, "workers": _taken(doors)} if door else used

    counted: dict[str, float] = {}

    def definitions(rate: float) -> dict[str, Any]:
        asked = counted["db"] * cores[2] / work[2] / rate if counted else miss(rate)
        share = {"share": min(asked, 1), "on_miss": True}
        steps = [
            _cpu(work[0]), _call(look), _call(link, **share), _to(MIDDLE, work[1], **share),
            _to(_STORES[0], work[2], **share),
        ]  # fmt: skip
        runtime: list[dict[str, Any]] = [
            {"target": a, "vcpus": c, "order": "shared"}
            for a, c in zip((API, MIDDLE, _STORES[0]), cores, strict=True)
        ]
        runtime[0]["queue_limit"] = 400
        if door:
            runtime[0]["concurrency"] = door
        return document(
            {"go": {"rate": str(rate), "request": {"at": API, "steps": steps}}}, runtime
        )

    limits = {"api": (API, CPU), "svc": (MIDDLE, CPU), "db": (_STORES[0], CPU)}
    if door:
        limits["workers"] = (API, "concurrency")
    return Shape(
        "a cache between two services",
        most,
        setup,
        definitions,
        [
            r
            for a, n in zip((API, MIDDLE, _STORES[0]), counts, strict=True)
            for r in _machines(a, n)
        ],
        limits,
        {"counts": counts, "cores": cores, "work": work, "look": look, "link": link,
         "miss": miss(most), "door": door},
        measured=counted,
    )  # fmt: skip


SHAPES: dict[str, Callable[[random.Random], Shape]] = {"chain": chain, "between": between}
shapes.SHAPES.update(SHAPES)
