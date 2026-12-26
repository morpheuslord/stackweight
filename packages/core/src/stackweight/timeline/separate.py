"""Playing the parts of a stack that have nothing to do with each other one by one.

A platform is often many services side by side, each with its own balancer, group and database.
What one of them does changes nothing for the others. A change is tried by playing the profile
again, and for that only the part that changed has to be played (:class:`Separately`); the others
do what they did before.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from operator import attrgetter
from typing import Any, Final

from stackweight.timeline.model import ActionModel, LoadModel, NodeModel, Pool, Station
from stackweight.timeline.pace import Others, Pace
from stackweight.timeline.parts import parts_of
from stackweight.timeline.profiles import Curve
from stackweight.timeline.schema import LoadProfileDef
from stackweight.timeline.simulate import Happening, Luck, Run, Series, simulate

__all__ = ["Place", "Separately", "of_part", "places_of"]

_LISTS: Final[Mapping[str, tuple[str, ...]]] = {
    "actions": ("offered", "attempts", "served", "errors", "mean", "p50", "p95", "p99"),
    "pools": ("ready", "paid", "billed", "door_wobble"),
    "stations": ("use", "lost", "wobble"),
}
"""The figures of a run with one entry for each action, pool or station."""
_TABLES: Final[Mapping[str, tuple[str, ...]]] = {
    "actions": ("beside", "split"),
    "pools": (
        "hosts", "hosts_billed", "age", "waiting", "worker_use", "occupied", "cold", "watched",
        "uneven", "why", "blind", "kept", "beyond_kept", "stands", "prepared",
    ),
    "stations": ("credits", "surplus", "capacity", "units"),
}  # fmt: skip
"""Those that only some of them have."""
_KEPT: Final = 64
"""The runs of one part of a stack that are kept, for changes that are tried again."""


@dataclass(frozen=True, slots=True)
class Place:
    """The positions of one part of a stack in the whole model, each list in rising order."""

    pools: tuple[int, ...]
    stations: tuple[int, ...]
    actions: tuple[int, ...]


class _Together:
    """Finds which things belong together, one pair after the other."""

    def __init__(self, count: int) -> None:
        self.above = list(range(count))

    def top(self, n: int) -> int:
        while self.above[n] != n:
            self.above[n] = n = self.above[self.above[n]]
        return n

    def join(self, first: int, others: Iterable[int]) -> None:
        for other in others:
            self.above[self.top(other)] = self.top(first)


def _pools_of(model: LoadModel, action: ActionModel) -> set[int]:
    """Return the pools an action comes to on its way."""
    places = {leg.pool for leg in action.legs} | {action.handler}
    for leg in action.legs:
        places |= {model.stations[s].pool for s in (leg.station, leg.connections) if s >= 0}
    return places - {-1}


def places_of(model: LoadModel) -> list[Place]:
    """Return the parts of a model that share no action, limit, queue, machine or rule.

    Pools that no action comes to are one part.
    """
    count = len(model.actions)
    found = _Together(count + len(model.pools))  # the actions first, then the pools
    by_name: dict[tuple[str, str], int] = {}

    def share(kind: str, name: str, who: int) -> None:
        found.join(by_name.setdefault((kind, name), who), (who,))

    for i, action in enumerate(model.actions):
        found.join(i, (count + p for p in _pools_of(model, action)))
        found.join(i, (leg.awaits for leg in action.legs if leg.awaits >= 0))
        for queue in action.queues | action.feeds:
            share("queue", queue, i)
    for members in parts_of(model).values():
        found.join(members[0], members)
    for station in model.stations:
        found.join(count + station.pool, {*station.work, *station.visits})
        if station.towards >= 0:
            found.join(count + station.pool, (count + station.towards,))
    for s, action_at in model.cold_work:
        found.join(action_at, (count + model.stations[s].pool,))
    for p, pool in enumerate(model.pools):
        found.join(count + p, (count + q for q in pool.connections))
        for moved in pool.network.values():
            found.join(count + p, moved)
        if pool.group.managed is not None:
            share("machines", pool.group.managed.group, count + p)
        if pool.group.hosts is not None and isinstance(pool.group.hosts.group, str):
            share("machines", pool.group.hosts.group, count + p)
    for nodes in model.nodes:
        here = (*range(nodes.first, nodes.first + nodes.count), *nodes.workloads.values())
        found.join(count + nodes.first, (count + p for p in here))
    parts: dict[int, tuple[list[int], list[int]]] = {}
    for i in range(count):
        parts.setdefault(found.top(i), ([], []))[1].append(i)
    idle: tuple[list[int], list[int]] = ([], [])
    for p in range(len(model.pools)):
        parts.get(found.top(count + p), idle)[0].append(p)
    everything = [*parts.values(), idle] if idle[0] else list(parts.values())
    out: list[Place] = []
    for pools, actions in everything:
        mine = set(pools)
        stations = (s for s, station in enumerate(model.stations) if station.pool in mine)
        out.append(Place(tuple(pools), tuple(stations), tuple(actions)))
    return out


def of_part(model: LoadModel, place: Place) -> LoadModel:
    """Return the model of one part, with positions of its own."""
    pools = {p: n for n, p in enumerate(place.pools)}
    stations = {s: n for n, s in enumerate(place.stations)}
    actions = {i: n for n, i in enumerate(place.actions)}
    pools[-1] = stations[-1] = actions[-1] = -1

    def by_action(given: Mapping[int, float]) -> dict[int, float]:
        return {actions[i]: units for i, units in given.items()}

    def station(old: Station) -> Station:
        return replace(
            old, pool=pools[old.pool], towards=pools[old.towards], work=by_action(old.work),
            visits=by_action(old.visits), square=by_action(old.square),
        )  # fmt: skip

    def pool(old: Pool) -> Pool:
        return replace(
            old,
            stations=[stations[s] for s in old.stations],
            cpu=None if old.cpu is None else stations[old.cpu],
            connections={pools[p]: size for p, size in old.connections.items()},
            network={name: by_action(moved) for name, moved in old.network.items()},
        )

    def action(old: ActionModel) -> ActionModel:
        legs = [
            replace(
                leg, station=stations[leg.station], pool=pools[leg.pool],
                connections=stations[leg.connections], awaits=actions[leg.awaits],
            )
            for leg in old.legs
        ]  # fmt: skip
        return replace(old, handler=pools[old.handler], legs=legs)

    def nodes(old: NodeModel) -> NodeModel:
        workloads = {name: pools[p] for name, p in old.workloads.items()}
        return replace(old, first=pools[old.first], workloads=workloads)

    return LoadModel(
        pools=[pool(model.pools[p]) for p in place.pools],
        stations=[station(model.stations[s]) for s in place.stations],
        actions=[action(model.actions[i]) for i in place.actions],
        clients=model.clients,
        goals=model.goals,
        cold_work={
            (stations[s], actions[i]): units
            for (s, i), units in model.cold_work.items()
            if s in stations
        },
        connection_limits={
            pools[p]: most for p, most in model.connection_limits.items() if p in pools
        },
        nodes=[nodes(n) for n in model.nodes if n.first in pools],
    )


def _put_in(whole: Run, places: Sequence[Place], runs: Sequence[Run]) -> Run:
    """Return the run of a stack with some of its parts replaced by runs of their own."""
    pairs = list(zip(places, runs, strict=True))

    def lists[T](pick: Callable[[Series], list[T]], kind: str) -> list[T]:
        out = list(pick(whole.series))
        for place, run in pairs:
            for n, value in zip(getattr(place, kind), pick(run.series), strict=True):
                out[n] = value
        return out

    def tables[T](pick: Callable[[Run], Mapping[int, T]], kind: str) -> dict[int, T]:
        out = dict(pick(whole))
        for place, run in pairs:
            where: tuple[int, ...] = getattr(place, kind)
            for n in where:
                out.pop(n, None)
            out |= {where[n]: value for n, value in pick(run).items()}
        return dict(sorted(out.items()))

    def named[T](pick: Callable[[Run], Mapping[str, T]]) -> dict[str, T]:
        out = dict(pick(whole))
        for run in runs:
            out |= pick(run)
        return out

    figures: dict[str, Any] = {
        name: lists(attrgetter(name), kind) for kind, names in _LISTS.items() for name in names
    }
    figures |= {
        name: tables(attrgetter(f"series.{name}"), kind)
        for kind, names in _TABLES.items()
        for name in names
    }
    figures["machines"] = named(attrgetter("series.machines"))
    return Run(
        whole.step_s,
        whole.times,
        Series(**figures),
        tables(attrgetter("changes"), "pools"),
        tables(attrgetter("table_changes"), "stations"),
        tables(attrgetter("node_changes"), "pools"),
        tables(attrgetter("interrupted"), "pools"),
        whole.happenings,
        named(attrgetter("machine_changes")),
    )


def _here(happenings: Sequence[Happening], place: Place) -> list[Happening]:
    """Return the events that touch a part, with its own positions."""
    pools = {p: n for n, p in enumerate(place.pools)}
    return [
        replace(event, pools=touched)
        for event in happenings
        if (touched := tuple(pools[p] for p in event.pools if p in pools))
    ]


class Separately:
    """Plays changes of a model through one profile: only the parts that a change is in.

    What a part does follows from its own model, and from how finely the whole is played. So a run
    is kept with the model it is of, and used again for one that is equal to it.
    """

    def __init__(
        self,
        model: LoadModel,
        profile: LoadProfileDef,
        curve: Curve,
        per_action: Mapping[int, Curve],
        happenings: Sequence[Happening],
    ) -> None:
        """Keep what stays the same between the changes; nothing is played yet."""
        self.model = replace(model, facts=set())
        self.profile = profile
        self.curve = curve
        self.per_action = per_action
        self.happenings = happenings
        self.pace = Pace()
        self.places = self._places(model)
        self.before = [of_part(model, place) for place in self.places]
        self.known: dict[Place, list[tuple[LoadModel, Run]]] = {}

    def _places(self, model: LoadModel) -> list[Place]:
        whole = Place(*(tuple(range(len(x))) for x in (model.pools, model.stations, model.actions)))
        # An empty cache fills with the requests of everybody, so the stack stays in one piece.
        return [whole] if self.profile.cold_cache is not None else places_of(model) or [whole]

    @cached_property
    def usual(self) -> Run:
        """The run of the model without a change."""
        return self._simulate(self.model, self.per_action, self.happenings, pace=self.pace)

    def lucky(self, pools: Collection[int]) -> Luck:
        """Return how the same load goes when scaling notices it early, and when late.

        Only the parts are played in which one of these pools is.
        """
        usual, places = self.usual, self.places
        found = [n for n, place in enumerate(places) if not {*pools}.isdisjoint(place.pools)]
        early, late = (
            _put_in(
                usual,
                [places[n] for n in found],
                [self._run(self.before[n], places[n], luck) for n in found],
            )
            for luck in (-1.0, 1.0)
        )
        return Luck(usual.series, early.series, late.series)

    def play(self, changed: LoadModel) -> Run:
        """Return the run of the model with a change.

        Raises:
            ValueError: The change ties parts together that had nothing to do with each other.
        """
        if self._places(changed) != self.places:
            msg = "a change must leave the parts of the stack as they are"
            raise ValueError(msg)
        parts = [of_part(changed, place) for place in self.places]
        if len(parts) == 1:
            return self.usual if parts == self.before else self._part(parts[0], self.places[0])
        other = [n for n, part in enumerate(parts) if part != self.before[n]]
        if not other:
            return self.usual
        whole = self.usual  # its pace is what the parts are played at
        runs = [self._part(parts[n], self.places[n]) for n in other]
        return _put_in(whole, [self.places[n] for n in other], runs)

    def _part(self, mine: LoadModel, place: Place) -> Run:
        known = self.known.setdefault(place, [])
        for before, run in known:
            if before == mine:
                return run
        run = self._run(mine, place)
        if len(known) < _KEPT:
            known.append((mine, run))
        return run

    def _run(self, mine: LoadModel, place: Place, luck: float = 0.0) -> Run:
        own = {n: self.per_action[i] for n, i in enumerate(place.actions) if i in self.per_action}
        others = self.pace.without(place.pools, place.stations) if len(self.places) > 1 else None
        here = _here(self.happenings, place)
        return self._simulate(replace(mine, facts=set()), own, here, others=others, luck=luck)

    def _simulate(
        self, model: LoadModel, per_action: Mapping[int, Curve], happenings: Sequence[Happening],
        *, pace: Pace | None = None, others: Others | None = None, luck: float = 0.0,
    ) -> Run:  # fmt: skip
        return simulate(
            model, self.curve, per_action=per_action, happenings=happenings,
            cold_cache=self.profile.cold_cache, clock=self.profile.clock, pace=pace, others=others,
            luck=luck,
        )  # fmt: skip
