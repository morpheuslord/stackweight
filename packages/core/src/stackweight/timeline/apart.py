"""The instances of a group where they are not all alike.

A zone with one instance gives it as much as another zone gives to three; an instance that has just
joined gets little while clients stay with the older ones. Such a group is divided into parts of
alike instances. Each part has queues, credits and places of its own, and a state is kept for it:
:meth:`Part.enter` puts it in the place of the group's, so everything that is worked out for a group
is worked out for a part, and :func:`merge` puts the parts together again.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Final

from stackweight.timeline.respond import Busy, Conditions

if TYPE_CHECKING:
    from stackweight.timeline.system import System

__all__ = ["Part", "Share", "divide", "merge", "views"]

_BY_STATION: Final = (
    "level", "wobble", "credits", "busy", "lost", "use", "used", "surplus", "slowed",
)  # fmt: skip
_BY_POOL: Final = (
    "ready", "crowd", "door_wobble", "door_scv", "waiting", "worker_use", "occupied", "older",
    "ahead",
)  # fmt: skip
_TOTALS: Final = frozenset({"used", "surplus", "ready", "ahead"})
_WORST: Final = frozenset({"use", "worker_use", "slowed"})
"""A group is as full as its fullest part, because that one fails first."""
_BY_LOAD: Final = frozenset({"lost"})


@dataclass(frozen=True, slots=True)
class Share:
    """Alike instances of a group.

    Attributes:
        key: What they go by from one step to the next.
        count: How many they are.
        load: The share of the group's requests that they get in all.
        fresh: Whether they have just joined, with nothing waiting.
    """

    key: str
    count: float
    load: float
    fresh: bool = False


@dataclass(slots=True)
class Part:
    """Some instances of a group and their state.

    Attributes:
        key: See :class:`Share`.
        load: See :class:`Share`.
        stations: The state of the group's stations there, by name and station.
        pool: The rest of the state, by name.
    """

    key: str
    load: float
    stations: dict[str, dict[int, Any]] = field(default_factory=dict)
    pool: dict[str, Any] = field(default_factory=dict)

    @property
    def count(self) -> float:
        """How many instances it has."""
        return float(self.pool["ready"])

    @property
    def zone(self) -> str:
        """The zone whose balancer it is behind; empty when all zones share one."""
        return self.key.partition("#")[0].partition("/")[0]

    @property
    def age(self) -> int:
        """Its place among those that joined: 0 for the instances that were there at the start."""
        joined = self.key.partition("#")[0].partition("/")[2]
        return int(joined) if joined else 0

    @staticmethod
    def of(system: System, p: int, key: str) -> Part:
        """Return a copy of a group's whole state."""
        part = Part(key, 1.0)
        part.leave(system, p)
        part.stations["busy"] = {s: replace(b, apart=()) for s, b in part.stations["busy"].items()}
        part.pool["older"] = list(part.pool["older"])
        return part

    def enter(self, system: System, p: int) -> None:
        """Let the group be these instances alone."""
        for name in _BY_STATION:
            there = getattr(system, name)
            for s, value in self.stations[name].items():
                there[s] = value
        for name, value in self.pool.items():
            getattr(system, name)[p] = value

    def leave(self, system: System, p: int) -> None:
        """Keep the state the group has now."""
        for name in _BY_STATION:
            there = getattr(system, name)
            self.stations[name] = {s: there[s] for s in system.model.pools[p].stations}
        self.pool = {name: getattr(system, name)[p] for name in _BY_POOL}

    def resize(self, system: System, count: float, fresh: Mapping[int, float]) -> None:
        """Change how many instances it has; what waits is spread over them."""
        before = self.count
        if count == before:
            return
        ratio = before / count
        for s, credits_left in self.stations["credits"].items():
            if ratio < 1:
                self.stations["credits"][s] = credits_left * ratio + fresh.get(s, 0.0) * (1 - ratio)
            if system.model.stations[s].per_instance:
                self.stations["level"][s] *= ratio
        self.pool["crowd"] *= ratio
        self.pool["older"] = []
        self.pool["ready"] = count

    def empty(self, fresh: Mapping[int, float]) -> None:
        """Let nothing wait there, as at instances that have just started."""
        for s in self.stations["level"]:
            self.stations["level"][s] = 0.0
            self.stations["busy"][s] = Busy()
            if s in fresh:
                self.stations["credits"][s] = fresh[s]
        self.pool["crowd"] = 0.0
        self.pool["waiting"] = (0.0, 0.0, 0.0)
        self.pool["older"] = []


def divide(
    system: System, p: int, shares: Sequence[Share], fresh: Mapping[int, float]
) -> list[Part]:
    """Return the parts of a group, with the state of those that were there already.

    Args:
        system: The system.
        p: The group.
        shares: The parts it is to have.
        fresh: The CPU credits and others that a new instance starts with, by station.
    """
    before = {part.key: part for part in system.parts[p]}
    out = []
    for share in shares:
        part = before.get(share.key)
        if part is None:
            part = Part.of(system, p, share.key)
            if share.fresh:
                part.empty(fresh)
            part.pool["ready"] = max(share.count, 1e-9)
        else:
            part.resize(system, max(share.count, 1e-9), fresh)
        part.load = share.load
        out.append(part)
    return out


def _joined(name: str, values: Sequence[Any], counts: Sequence[float], loads: Sequence[float],
            ) -> float:  # fmt: skip
    if name in _TOTALS:
        return float(sum(values))
    if name in _WORST:
        return float(max(values))
    weights = loads if name in _BY_LOAD else counts
    total = sum(weights)
    return float(sum(w * v for w, v in zip(weights, values, strict=True)) / max(total, 1e-12))


def _average(parts: Sequence[tuple[float, Busy]]) -> Busy:
    """Return the state that has the average wait of all."""
    chance = sum(load * busy.chance for load, busy in parts)
    fullest = max((busy for _, busy in parts), key=lambda busy: busy.use)

    def mean(name: str) -> float:
        return float(sum(load * getattr(busy, name) for load, busy in parts))

    wait = sum(load * busy.chance * busy.wait_ms for load, busy in parts)
    return replace(
        fullest,
        chance=chance,
        wait_ms=wait / chance if chance > 0 else 0.0,
        backlog_ms=mean("backlog_ms"),
        stretch=mean("stretch"),
        certain=mean("certain"),
        apart=tuple(parts),
    )


def merge(system: System, p: int, parts: Sequence[Part]) -> None:
    """Give a group the state that its parts have together."""
    counts, loads = [part.count for part in parts], [part.load for part in parts]
    for name in _BY_STATION:
        there = getattr(system, name)
        for s in system.model.pools[p].stations:
            values = [part.stations[name][s] for part in parts]
            if name == "busy":
                there[s] = _average(list(zip(loads, values, strict=True)))
            elif not system.model.stations[s].per_instance and name in ("level", "credits"):
                there[s] = float(sum(values))
            else:
                there[s] = _joined(name, values, counts, loads)
    for name in _BY_POOL:
        values = [part.pool[name] for part in parts]
        if name == "older":
            system.older[p] = []
        elif name == "waiting":
            chance = sum(n * w[0] for n, w in zip(loads, values, strict=True))
            wait = sum(n * w[0] * w[1] for n, w in zip(loads, values, strict=True))
            later = sum(n * w[2] for n, w in zip(loads, values, strict=True))
            system.waiting[p] = (chance, wait / chance if chance > 0 else 0.0, later)
        else:
            getattr(system, name)[p] = _joined(name, values, counts, loads)


def views(at: Conditions, p: int, parts: Sequence[Part]) -> list[tuple[float, Conditions]]:
    """Return the conditions at each part of a group, with the share of the requests there."""
    out = []
    for part in parts:
        busy, workers, door = list(at.busy), list(at.workers), list(at.door)
        for s, own in part.stations["busy"].items():
            busy[s] = own
        workers[p] = part.pool["waiting"]
        if door:
            door[p] = part.pool["door_scv"]
        rest = {q: other for q, other in at.views.items() if q != p}
        out.append((part.load, replace(at, busy=busy, workers=workers, door=door, views=rest)))
    return out
