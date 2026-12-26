"""The instances of a group where they are not all alike.

A zone with one instance gives it as much as another zone gives to three; an instance that has just
joined gets little while clients stay with the older ones. Such a group is divided into parts of
alike instances. Each part has queues, credits and places of its own, and a state is kept for it:
:meth:`Part.enter` puts it in the place of the group's, so everything that is worked out for a group
is worked out for a part, and :func:`merge` puts the parts together again.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from operator import attrgetter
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
_SHARED: Final = frozenset({"level", "credits"})
"""What the parts have together of a limit that is one for the whole group."""
_STATIONS_OF: Final = attrgetter(*_BY_STATION)
_POOLS_OF: Final = attrgetter(*_BY_POOL)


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
        zone: The zone whose balancer it is behind; empty when all zones share one.
        age: Its place among those that joined: 0 for the instances that were there at the start.
    """

    key: str
    load: float
    stations: dict[str, dict[int, Any]] = field(default_factory=dict)
    pool: dict[str, Any] = field(default_factory=dict)
    zone: str = field(init=False)
    age: int = field(init=False)

    def __post_init__(self) -> None:
        """Read what the key says."""
        if self.key.startswith("@"):  # an instance with a weight of its own
            self.zone, self.age = "", 0
            return
        self.zone, _, joined = self.key.partition("#")[0].partition("/")
        self.age = int(joined) if joined else 0

    @property
    def count(self) -> float:
        """How many instances it has."""
        return float(self.pool["ready"])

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
        for there, name in zip(_STATIONS_OF(system), _BY_STATION, strict=True):
            for s, value in self.stations[name].items():
                there[s] = value
        for there, name in zip(_POOLS_OF(system), _BY_POOL, strict=True):
            there[p] = self.pool[name]

    def leave(self, system: System, p: int) -> None:
        """Keep the state the group has now."""
        places = system.model.pools[p].stations
        for there, name in zip(_STATIONS_OF(system), _BY_STATION, strict=True):
            self.stations[name] = {s: there[s] for s in places}
        for there, name in zip(_POOLS_OF(system), _BY_POOL, strict=True):
            self.pool[name] = there[p]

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


def _average(shares: Sequence[float], found: Sequence[Busy]) -> Busy:
    """Return the state that has the average wait of all."""
    fullest = found[0]
    chance = wait = backlog = stretch = certain = 0.0
    for share, busy in zip(shares, found, strict=True):
        if busy.use > fullest.use:
            fullest = busy
        chance += share * busy.chance
        wait += share * busy.chance * busy.wait_ms
        backlog += share * busy.backlog_ms
        stretch += share * busy.stretch
        certain += share * busy.certain
    return Busy(
        fullest.use, chance, wait / chance if chance > 0 else 0.0, backlog, stretch, certain,
        fullest.wait_scv, fullest.residual_ms, fullest.wait_shape, fullest.pauses,
        tuple(zip(shares, found, strict=True)),
    )  # fmt: skip


def merge(system: System, p: int, parts: Sequence[Part]) -> None:
    """Give a group the state that its parts have together."""
    loads, counts = [part.load for part in parts], [part.count for part in parts]
    by_load, by_count = (
        [n / max(sum(weights), 1e-12) for n in weights] for weights in (loads, counts)
    )
    stations = system.model.stations
    for there, name in zip(_STATIONS_OF(system), _BY_STATION, strict=True):
        rows = [part.stations[name] for part in parts]
        if name == "busy":
            for s in rows[0]:
                there[s] = _average(loads, [row[s] for row in rows])
            continue
        how = max if name in _WORST else None
        weights = by_load if name in _BY_LOAD else by_count
        for s in rows[0]:
            values = [row[s] for row in rows]
            if how is not None:
                there[s] = how(values)
            elif name in _TOTALS or (name in _SHARED and not stations[s].per_instance):
                there[s] = sum(values)
            else:
                there[s] = math.sumprod(weights, values)
    for there, name in zip(_POOLS_OF(system), _BY_POOL, strict=True):
        values = [part.pool[name] for part in parts]
        if name == "older":
            there[p] = []
        elif name == "waiting":
            chance = wait = later = 0.0
            for share, (own, each, behind) in zip(loads, values, strict=True):
                chance += share * own
                wait += share * own * each
                later += share * behind
            there[p] = (chance, wait / chance if chance > 0 else 0.0, later)
        elif name in _TOTALS:
            there[p] = sum(values)
        elif name in _WORST:
            there[p] = max(values)
        else:
            there[p] = math.sumprod(by_count, values)


def by_queue(
    at: Conditions, p: int, behind: Sequence[tuple[float, float]]
) -> list[tuple[float, Conditions]]:
    """Return the conditions at the instances of a group that have longer queues than the newest.

    Args:
        at: The conditions on average.
        p: The group, whose requests wait for a place.
        behind: The chance of coming to each kind of instance, and how much longer that takes, in
            milliseconds.
    """
    chance, wait, later = at.workers[p]
    later = max(later - math.sumprod(*zip(*behind, strict=True)), 0.0)
    out = []
    for share, more in ((1 - math.fsum(n for n, _ in behind), 0.0), *behind):
        workers = list(at.workers)
        workers[p] = (chance, wait, later + more)
        out.append((share, replace(at, workers=workers, views={})))
    return out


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
        here = Conditions(busy, workers, at.slower, at.cold, door, at.replies, rest)
        out.append((part.load, here))
    return out
