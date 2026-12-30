"""The state of a model at one moment, and how it moves.

:class:`System` pushes a rate of events per action through the pools in order. At each station
the work is compared with what the ready instances can do. Work over a quota is refused; work
that takes turns waits, and the queue grows while demand is above capacity. What a full station
does not finish never reaches the stations behind it, so a slow front end shields a database,
and a database that recovers sees the backlog arrive.

With a step length the queues move through time (:func:`~stackweight.timeline.queueing.settle`);
without one the steady state of the given rates is worked out.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache, partial
from operator import attrgetter
from typing import Final, NamedTuple

from stackweight.timeline.ahead import Beside
from stackweight.timeline.apart import Part, Share, by_queue, divide, merge, views
from stackweight.timeline.awaiting import Reply, asked, awaited_first, reached
from stackweight.timeline.bursts import ALWAYS, bursts
from stackweight.timeline.facts import value_of
from stackweight.timeline.growing import refused_at_rest
from stackweight.timeline.handed import (
    Compared,
    Hand,
    Regular,
    compared,
    of_servers,
    picked,
    regular,
    turned,
    turns_until,
)
from stackweight.timeline.looped import Looped, Turns, looped
from stackweight.timeline.model import ActionModel, LoadModel, Pool, Station
from stackweight.timeline.queueing import (
    Moved,
    Order,
    Server,
    Workers,
    crowd_behind,
    departing,
    erlang_b,
    erlang_c,
    in_system,
    merged,
    settle,
    wait_scv,
)
from stackweight.timeline.readers.aws_functions import usual_pace
from stackweight.timeline.respond import Busy, Conditions, at_each, leg_moments, moments
from stackweight.timeline.sliced import Pauses, Standstill, shorter, standstill
from stackweight.timeline.spreading import at_rest, by_chance, evens_out
from stackweight.timeline.unlike import Line, Mix, line_for, longer, split
from stackweight.timeline.wandering import settled_queues, wandering_wait

__all__ = ["Missing", "Outcome", "System"]

_QUIET: Final = 0.9
"""Under this utilisation a queue of short requests settles within a step (:func:`_settles`), so its
state needs no history."""
_SHEDS: Final = 0.05
"""A queue that refuses this much is full most of the time, not by chance."""
_ALIKE: Final = 0.05
"""Queues that differ by less than this part are taken as one."""
_LONGEST_MS: Final = 1e9
_CONNECTIONS: Final = "pool_connections"
_ONE_LINE: Final = 256
"""Places up to which instances that share a queue are taken as one; with more the difference
between one line and several is lost."""
_APART: Final = 4
"""Copies of a service that are followed one by one; more are taken together."""
_FEW_RUNS: Final = 0.3
"""Under this share of the runs a function may have at once, no message waits for one."""
_FILLS: Final = 0.85
"""A service this busy when all places before it are taken is what fills them."""
_CROWDS: Final = 0.9
"""How full an instance with more clients than others has to be for it to matter how long they
stay."""
_LONG_STAY: Final = 3600.0
"""Clients that stay longer than this are where they are for good, as far as a load lasts."""
_TURNS: Final = 60
"""The most parts of half a stay that are looked at one after the other."""
_STANDS: Final = 0.01
"""When the longest queue changes by less than this part in one of them, it has settled."""
_FEW_PICKED: Final = 0.02
"""Under this share of requests that a balancer picks an instance for, it makes no difference."""
_SAME_BRANCH: Final = 1.05
"""Parts that at most this many times as many requests have to do belong to the same branch."""


class _Stream(NamedTuple):
    """The requests that leave a queue, or come from outside.

    Attributes:
        rate: Requests a second from all sources.
        sources: How many instances they come from.
        came: Squared coefficient of variation of the gaps between arrivals at one of them.
        own: The same of the work done there.
        use: How busy one of them is.
        servers: The servers of one of them.
    """

    rate: float
    sources: float
    came: float
    own: float = 1.0
    use: float = 0.0
    servers: int = 1

    def seen(self, use: float) -> float:
        """Return how uneven the gaps look to a queue that is this busy."""
        if self.use <= 0 or (self.came == 1.0 and self.own == 1.0):
            return self.came
        return departing(self.servers, self.use, self.came, self.own, use)


def _side_by_side(streams: Sequence[_Stream]) -> _Stream:
    """Return the requests that leave instances of several kinds, as from so many alike ones."""
    first, *others = streams
    rate = sum(one.rate for one in streams)
    if all(one is first for one in others) or rate <= 0:
        return first
    came, own, use = (
        sum(one.rate * value for one, value in zip(streams, values, strict=True)) / rate
        for values in zip(*((one.came, one.own, one.use) for one in streams), strict=True)
    )
    return _Stream(rate, sum(one.sources for one in streams), came, own, use, first.servers)


class _Plan(NamedTuple):
    """The stations of a pool by how requests come to them, each in the order of the pool.

    Attributes:
        pooled: Its connection pools.
        held: Those that a request holds something of.
        others: Queues and quotas.
    """

    pooled: list[int]
    held: list[int]
    others: list[int]

    @staticmethod
    def of(model: LoadModel, pool: Pool) -> _Plan:
        """Sort the stations of a pool."""
        stations = model.stations
        pooled = [s for s in pool.stations if stations[s].dimension == _CONNECTIONS]
        held = [s for s in pool.stations if stations[s].kind == "held" and s not in pooled]
        return _Plan(pooled, held, [s for s in pool.stations if s not in (*pooled, *held)])


class _Place(NamedTuple):
    """A queue inside a closed network.

    Attributes:
        owner: Its station, or -1 for the CPU of the instance itself.
        server: Its servers, and the seconds a request needs there on average over all requests.
        others: Requests of the other instances that are there meanwhile.
        load: The share of it that work from elsewhere needs.
    """

    owner: int
    server: Server
    others: float
    load: float


class Left(NamedTuple):
    """Instances that had a backlog when others were added.

    Attributes:
        instances: How many they are.
        present: The requests at each.
        wobble: How much of these is chance (:class:`Moved`).
    """

    instances: float
    present: float
    wobble: float


class _Queue(NamedTuple):
    """The queue of one instance after a step.

    Attributes:
        present: Requests in and before it.
        finished: Requests a second it finished.
        full: The most it can.
        lost: Share of what came that was not let in.
        failed: Share of what came that failed.
    """

    present: float
    finished: float
    full: float
    lost: float
    failed: float


@dataclass(slots=True)
class Outcome:
    """What one step did.

    Attributes:
        served: Events per second finished, by action.
        kept: Share of the events that did not fail, by action.
        mean: Average response time in milliseconds, by action.
        variance: Its variance, by action.
        saturated: Stations at or over their capacity in a steady state.
    """

    served: list[float]
    kept: list[float]
    mean: list[float]
    variance: list[float]
    saturated: list[int] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Missing:
    """The requests that miss a cache.

    Attributes:
        in_line: How many stand in line before a service or a connection to it.
        at_work: How many are being answered, side by side.
        coming: How many a second are let in to wait for an answer.
        let_in: Requests of any kind that are let in, as a multiple of the average load.
    """

    in_line: float
    at_work: float
    coming: float
    let_in: float


class System:
    """Queues, credits and instances of a model at one moment.

    Attributes:
        model: The model.
        ready: Instances that serve, by pool.
        factor: Share of its capacity each pool has left (an event can take some).
        factor: The share of its capacity that an event leaves each pool.
        speed: The share that it leaves each instance that still serves.
        slower: How many times longer each pool takes to answer.
        capacity: Capacity of each station, per instance; changes for tables that scale.
        use: Utilisation of each station: demand over what it sustains.
        level: Requests in the system of each queue, per instance.
        credits: Burst credits left at each station, per instance.
        surplus: Units used without credits this step, in all, by station.
        lost: Share of the arriving work refused or given up this step, by station.
        cold: Share of requests that start a new environment, and its time, by pool.
        used: Units a second each station finished this step, in all.
        kept: Environments of a function that are ready before requests come, by pool.
        beyond_kept: Share of its requests that need another one, by pool.
        warmth: How cold the caches are: 0 is as usual, 1 is empty.
        crowd: Requests in and before the instances of a pool with limited workers, each.
        held_at_rest: How long an event holds each connection pool when nothing queues, by action.
        occupied: Share of a pool's workers, or of the runs it may have, that are taken.
        older: Instances that had a backlog when others were added, by pool: how many, and the
            requests in and before each. New instances take new requests; those that already wait
            stay where they are, so the queues differ until both are as long.
        behind: What waiting there means for a request, by pool: the chance of coming to such
            instances, and how much longer it takes than at the newest, in milliseconds.
        ahead: What those instances finish more of than as many new ones, in units a second of the
            CPU, by pool.
        wobble: How much of the queue at each station is chance (:class:`Moved`); the rest is there
            for sure, so a measurement of it is too.
        door_wobble: The same for the queue before the instances of a pool with limited workers.
        door_scv: How much the wait of those that wait there varies.
        shed: Actions whose requests met a full queue this step.
        seen: The actions as those of their requests met them that were answered.
        replies: How long the actions take that others wait for.
        asked: Where the runs of those actions come from.
        parts: The kinds of instances of a pool that are not all alike; empty for the others.
        blind: The share of a pool's requests that go to instances which are gone, because no
            check has noticed yet.
        beside: While one kind of a pool's instances is looked at: the events a second of each
            action that go to the others.
        among: And how many instances its balancer chooses from; 0 for all there are.
        turns: And how many requests its balancer hands out until one of them gets its next.
        picked: The share of the requests of each pool that its balancer hands out; the others
            follow their client.
        met: What the requests of the last step met.
        needed: The use of a station with all that a full limit before it has refused.
        plans: The stations of each pool by how requests come to them.
        holders: Whether the requests of an action hold a connection, by action.
        alone: Whether they come one at a time.
    """

    def __init__(self, model: LoadModel) -> None:
        """Start with empty queues and the credits of a system that has been running."""
        self.model = model
        pools, stations = model.pools, model.stations
        self.ready = [max(p.instances, 1e-9) for p in pools]
        self.factor = [1.0] * len(pools)
        self.speed = [1.0] * len(pools)
        self.slower = [1.0] * len(pools)
        self.capacity = [s.capacity for s in stations]
        self.use = [0.0] * len(stations)
        self.level = [0.0] * len(stations)
        self.credits = [s.burst.credits if s.burst is not None else 0.0 for s in stations]
        self.surplus = [0.0] * len(stations)
        self.lost = [0.0] * len(stations)
        self.used = [0.0] * len(stations)
        self.cold = [(0.0, p.group.cold_start_ms) for p in pools]
        elastics = [p.group.elastic for p in pools]
        self.kept = [e.kept.count if e is not None and e.kept is not None else 0.0
                     for e in elastics]  # fmt: skip
        self.beyond_kept = [1.0] * len(pools)
        self.busy = [Busy() for _ in stations]
        self.waiting = [(0.0, 0.0, 0.0)] * len(pools)
        self.crowd = [0.0] * len(pools)
        self.worker_use = [0.0] * len(pools)
        self.occupied = [0.0] * len(pools)
        self.older: list[list[Left]] = [[] for _ in pools]
        self.behind: list[tuple[tuple[float, float], ...]] = [()] * len(pools)
        self.ahead = [0.0] * len(pools)
        self.parts: list[list[Part]] = [[] for _ in pools]
        self.blind = [0.0] * len(pools)
        self.beside: list[float] = []
        self.among = self.turns = 0.0
        self.warmth = self._shown = 0.0
        self.actions = model.actions
        self.seen = list(model.actions)
        self.wobble = [1.0] * len(stations)
        self.door_wobble = [1.0] * len(pools)
        self.door_scv = [1.0] * len(pools)
        self.shed: set[int] = set()
        self.bounded: dict[int, tuple[float, float, float, float | None]] = {}
        self.slowed = [1.0] * len(stations)
        self.pressed: dict[int, float] = {}
        self.needed: dict[int, float] = {}
        self.streams: dict[int, _Stream] = {}
        self.plans = [_Plan.of(model, pool) for pool in pools]
        self.holders = [any(leg.connections >= 0 for leg in a.legs) for a in model.actions]
        self.alone = [action.together <= 1 for action in model.actions]
        arrivals = model.clients.arrivals
        self.arrival_scv = 1.0 if arrivals is None else arrivals * arrivals
        timeout = model.clients.timeout
        self.patience_s = timeout if timeout is not None else value_of("client.timeout_s")
        self.inside = [0.0] * len(model.actions)
        self.asked = asked(model.actions)
        self.order = awaited_first(model.actions)
        self.picked = [
            picked(model.rate_at(p), pool.group.dispatch.clients, pool.group.dispatch.sticky)
            if pool.group.dispatch is not None
            else 1.0
            for p, pool in enumerate(pools)
        ]
        self.replies: dict[int, Reply] = {}
        self.within = [reached(model, i, closed=True) for i in range(len(model.actions))]
        self.runs = {j: n for found in self.within for j, n in found.items()}
        self.came: dict[int, float] = {}
        idle = self.met = self.conditions()
        found = {}
        for i in self.order:
            action = model.actions[i]
            found[i] = mean, variance, _, _ = moments(action, i, stations, idle)
            if i in self.asked:
                self.replies[i] = Reply(mean, variance, mean, action)
        resting = [found[i] for i in range(len(model.actions))]
        self.at_rest = [max(inside, 1e-6) for _, _, inside, _ in resting]
        self.rest_variance = [variance for _, _, _, variance in resting]
        self.inside = list(self.at_rest)
        self.held = [self._held(i) for i in range(len(model.actions))]
        self.held_at_rest = [{s: mean for s, (mean, _) in held.items()} for held in self.held]

    def conditions(self) -> Conditions:
        """Return what response times depend on right now."""
        now = Conditions(
            self.busy, self.waiting, self.slower, self.cold, self.door_scv, self.replies
        )
        found = {p: views(now, p, parts) for p, parts in enumerate(self.parts) if parts}
        for p, behind in enumerate(self.behind):
            if behind and p not in found and self.model.pools[p].workers is not None:
                found[p] = by_queue(now, p, behind)
        if found:
            now.views = found
        return now

    def _held(self, i: int) -> dict[int, tuple[float, float]]:
        """Return how long one event holds each connection pool: average and variance."""
        out: dict[int, tuple[float, float]] = {}
        if not self.holders[i]:
            return out
        action, now = self.actions[i], self.conditions()
        for leg in action.legs:
            if leg.connections < 0:
                continue
            mean, variance = leg_moments(leg, self.model.stations, i, now)
            share = leg.share
            before = out.get(leg.connections, (0.0, 0.0))
            spread = share * (variance + mean * mean) - (share * mean) ** 2
            out[leg.connections] = (before[0] + share * mean, before[1] + spread)
        return out

    def _empty(self, warmth: float) -> None:
        """Let more requests take the steps that follow a miss while the caches are cold."""
        self._shown = warmth
        self.actions = [
            replace(
                action,
                legs=[
                    replace(leg, share=leg.share + (1 - leg.share) * warmth) if leg.on_miss else leg
                    for leg in action.legs
                ],
            )
            if warmth > 0 and any(leg.on_miss for leg in action.legs)
            else action
            for action in self.model.actions
        ]

    def usual_misses(self) -> tuple[float, float]:
        """Return the requests a second that ask a cache, and the share of them that miss.

        Both are those of the average load, with the caches as they usually are.
        """
        asking = missed = 0.0
        for i, action in enumerate(self.model.actions):
            shares = [leg.share for leg in action.legs if leg.on_miss]
            shares += [
                self.model.stations[s].work[i] / cold
                for (s, a), cold in self.model.cold_work.items()
                if a == i and cold > 0 and not shares
            ]
            if shares:
                asking += action.rate
                missed += action.rate * max(shares)
        return (asking, min(missed / asking, 0.999)) if asking > 0 else (0.0, 0.0)

    def _meets(self, index: int, action: int) -> float:
        """Return the chance that a request comes to a station at all, 1 at most."""
        station = self.model.stations[index]
        if station.dimension == _CONNECTIONS:
            legs = self.actions[action].legs
            return max((leg.share for leg in legs if leg.connections == index), default=0.0)
        return min(self._visits(index, action), 1.0)

    def _visits(self, index: int, action: int) -> float:
        """Return how often a request comes to a station, with the caches as they are."""
        station = self.model.stations[index]
        visits, usual = station.visits.get(action, 1.0), station.work.get(action, 0.0)
        return visits * self.work_of(index, action) / usual if self.warmth > 0 and usual else visits

    def _pass_on(self, index: int, users: Sequence[int], flow: list[float], passed: float) -> None:
        """Let only a part of what comes to a station go on; the other requests don't notice."""
        for a in users:
            flow[a] *= 1 - self._meets(index, a) * (1 - passed)

    def misses(self, offered: Sequence[float]) -> Missing:
        """Say what the requests that miss a cache do now."""
        line = work = coming = passed = usual = 0.0
        for i, action in enumerate(self.actions):
            legs = [leg for leg in action.legs if leg.on_miss]
            # With a connection pool the requests at the service behind it are counted there.
            stations = {leg.connections if leg.connections >= 0 else leg.station for leg in legs}
            stations.discard(-1)
            share = max((leg.share for leg in legs), default=0.0)
            if not legs:  # reads given as operations: the queues they go to
                stations = {s for s, a in self.model.cold_work if a == i}
                share = max((self._meets(s, i) for s in stations), default=0.0)
            if not stations and not legs:
                continue
            let_in = offered[i] * math.prod(1 - self.lost[s] for s in stations)
            usual += self.model.actions[i].rate
            passed += let_in
            coming += let_in * share
            work += let_in * sum(leg.share * leg.base_ms for leg in legs if leg.station < 0) / 1000
            for s in stations:
                station = self.model.stations[s]
                count = self.ready[station.pool] if station.per_instance else 1.0
                mine = offered[i] * self._visits(s, i)
                all_of_it = sum(offered[a] * self._visits(s, a) for a in station.work) or mine
                share = count * (mine / all_of_it if all_of_it > 0 else 0.0)
                # Work on a shared CPU is all under way; connections are given out in order.
                beside = station.servers if station.order in ("in_order", "looped") else math.inf
                work += min(self.level[s], beside) * share
                line += max(self.level[s] - beside, 0.0) * share
        return Missing(line, work, coming, passed / usual if usual > 0 else 1.0)

    def work_of(self, index: int, action: int) -> float:
        """Return the units one event puts on a station now, with the caches as they are."""
        units = self.model.stations[index].work.get(action, 0.0)
        if self.warmth > 0:
            cold = self.model.cold_work.get((index, action))
            if cold is not None:
                units += (cold - units) * self.warmth
        return units

    def step(self, offered: Sequence[float], length: float | None) -> Outcome:
        """Serve ``offered`` events per second for ``length`` seconds, or for ever.

        Args:
            offered: Events per second by action.
            length: Seconds; None works out the steady state.
        """
        model = self.model
        if self.warmth != self._shown:
            self._empty(self.warmth)
        flow = list(offered)
        kept = [1.0] * len(flow)
        self.shed.clear()
        self.bounded.clear()
        self.pressed.clear()
        self.needed.clear()
        self.streams.clear()
        self.came.clear()
        saturated: list[int] = []
        for p, pool in enumerate(model.pools):
            if self.asked:
                self._ask(p, offered, flow)
            if self.factor[p] <= 0 and not pool.backlog_only:
                self._gone(p, flow, kept)
            elif self.blind[p] > 0:
                self._gone(p, flow, kept, self.blind[p])
            if self.parts[p]:
                saturated += self._each_part(p, flow, kept, length)
            else:
                saturated += self._serve(p, flow, kept, length)
        mean, variance = [0.0] * len(flow), [0.0] * len(flow)
        now = self.met = self.conditions()
        refused = max(self.lost, default=0.0) > 0
        for i in self.order:
            action = self.actions[i]
            if self.asked:
                self._hear(action, i, flow, kept)
            seen = self.seen[i] = self._answered(i, action) if refused else action
            mean[i], variance[i], self.inside[i], _ = moments(seen, i, model.stations, now)
            if i in self.asked:
                self.replies[i] = Reply(mean[i], variance[i], self.replies[i].rest, seen)
            self.held[i] = self._held(i)
        return Outcome(flow, kept, mean, variance, saturated)

    def _serve(
        self, p: int, flow: list[float], kept: list[float], length: float | None
    ) -> list[int]:
        """Serve what comes to one pool; return the stations that are over capacity for good."""
        model = self.model
        pool = model.pools[p]
        saturated: list[int] = []
        if pool.group.elastic is not None and pool.group.elastic.kind == "function":
            self._functions(p, pool, flow, kept, length)
        workers, plan = pool.workers is not None, self.plans[p]
        pooled = plan.pooled
        for index in plan.held:  # who finds no room never gets to a queue
            self._held_limit(index, model.stations[index], flow, kept, length)
        for index in plan.others:
            station = model.stations[index]
            if station.kind == "rate":
                self._quota(index, station, flow, kept, length)
            elif workers and index == pool.cpu:
                continue
            elif self._queue(index, station, pool, flow, kept, length):
                saturated.append(index)
        if workers and self._workers(p, pool, flow, kept, length) and pool.stations:
            saturated.append(pool.cpu if pool.cpu is not None else pool.stations[0])
        # A request asks for a connection once it has a worker and a CPU, never before.
        for index in pooled:
            if workers:
                self._pool_inside(index, model.stations[index], flow)
            elif self._queue(index, model.stations[index], pool, flow, kept, length):
                saturated.append(index)
        return saturated

    def _each_part(
        self, p: int, flow: list[float], kept: list[float], length: float | None
    ) -> list[int]:
        """Serve a pool whose instances are not alike, one kind of them after the other.

        Which instance has most clients changes as they come and go. One that gets more than it
        can do has a queue that grows for about as long as a client stays; after that another one
        has it. So where instances are full, the time is taken in parts of half a stay, and after
        each the queues go a part of the way to the average one.
        """
        stays = self._stays(p)
        if length is None and stays < math.inf:
            came, before = list(flow), list(kept)
            saturated = self._part_by_part(p, flow, kept, None)
            use = [self._use_of(part) for part in self.parts[p]]
            count = sum(part.count for part in self.parts[p])
            whole = sum(u * part.count for u, part in zip(use, self.parts[p], strict=True)) / count
            if max(use) < _CROWDS or whole >= 1:
                return saturated
            flow[:] = came
            answers = before
            for _ in range(_TURNS):
                there, answers, long = list(came), list(before), self._longest(p)
                self._part_by_part(p, there, answers, stays / 2)
                self._change_places(p, 0.5)
                if abs(self._longest(p) - long) <= _STANDS * max(long, 1.0):
                    break
            kept[:] = answers
            self._wander(p, whole, stays, came)
            return []
        if length is None or stays == math.inf:
            return self._part_by_part(p, flow, kept, length)
        parts = 1
        if max(self._use_of(part) for part in self.parts[p]) >= _CROWDS:
            parts = min(math.ceil(2 * length / stays), _TURNS)
        came, before = list(flow), list(kept)
        flow[:] = kept[:] = [0.0] * len(flow)
        saturated = []
        for _ in range(parts):
            own, good = list(came), list(before)
            saturated = self._part_by_part(p, own, good, length / parts)
            self._change_places(p, length / parts / stays)
            for i, x in enumerate(own):
                flow[i] += x / parts
                kept[i] += good[i] / parts
        uses = [self._use_of(part) * part.count for part in self.parts[p]]
        self._wander(p, sum(uses) / sum(part.count for part in self.parts[p]), stays, came)
        return saturated

    def _stays(self, p: int) -> float:
        """Return how long clients stay where chance decides which instance has more of them."""
        given = self.model.pools[p].group.dispatch
        if given is None or not 0 < given.sticky < _LONG_STAY:
            return math.inf
        if "#" not in self.parts[p][0].key:
            return math.inf
        return given.sticky / evens_out(given, sum(part.count for part in self.parts[p]))

    def _wander(self, p: int, whole: float, stays: float, flow: Sequence[float]) -> None:
        """Add what the kinds of instances leave out: how far and how long their loads wander.

        They stand for the usual difference between instances. Now and then it is larger, or takes
        longer to go, and most of the waiting comes from then.
        """
        pool, parts = self.model.pools[p], self.parts[p]
        given = pool.group.dispatch
        if given is None or whole >= 1:
            return
        count = sum(part.count for part in parts)
        deviation = by_chance(given, count, 1 - self.picked[p])
        queues = settled_queues([self._use_of(x) for x in parts], [x.count for x in parts], stays)
        usual = sum(part.load * queue for part, queue in zip(parts, queues, strict=True))
        more = wandering_wait(whole, deviation, stays) - usual
        if more <= 0:
            return
        if usual <= 0:  # it is the busiest one that has too much then
            busiest = max(parts, key=self._use_of)
            queues, usual = [float(part is busiest) for part in parts], busiest.load
        for part, queue in zip(parts, queues, strict=True):
            self._wait_longer(pool, part, more * queue / usual * 1000, flow)
        merge(self, p, parts)

    def _wait_longer(self, pool: Pool, part: Part, later_ms: float, flow: Sequence[float]) -> None:
        """Let all requests at some instances wait longer."""
        if pool.workers is not None:
            taken, wait, before = part.pool["waiting"]
            part.pool["waiting"] = (taken, wait, before + later_ms)
        elif pool.cpu is not None:
            busy = part.stations["busy"][pool.cpu]
            station = self.model.stations[pool.cpu]
            _, work, _ = station.mixed(flow)
            busy.backlog_ms += later_ms
            if work > 0:
                each_ms = work * station.servers / self.capacity[pool.cpu] * 1000
                busy.stretch += later_ms / each_ms
                busy.certain += later_ms / each_ms

    def _use_of(self, part: Part) -> float:
        """Return the use of the fullest limit of some instances."""
        return float(max([part.pool["worker_use"], *part.stations["use"].values()]))

    def _longest(self, p: int) -> float:
        """Return the requests at the instance with the most of them."""
        return float(max(
            max([part.pool["crowd"], *part.stations["level"].values()]) for part in self.parts[p]
        ))  # fmt: skip

    def _change_places(self, p: int, stays: float) -> None:
        """Let the queues of a zone's instances be nearer to the average after some stays."""
        stations, left = self.model.stations, math.exp(-stays)
        own = [s for s in self.model.pools[p].stations if stations[s].per_instance]
        for zone in {part.zone for part in self.parts[p]}:
            here = [part for part in self.parts[p] if part.zone == zone]
            count = sum(part.count for part in here)
            for s in own:
                levels = [part.stations["level"] for part in here]
                even = sum(at[s] * part.count for at, part in zip(levels, here, strict=True))
                for at in levels:
                    at[s] = even / count + (at[s] - even / count) * left
            even = sum(part.pool["crowd"] * part.count for part in here) / count
            for part in here:
                part.pool["crowd"] = even + (part.pool["crowd"] - even) * left

    def _part_by_part(
        self, p: int, flow: list[float], kept: list[float], length: float | None
    ) -> list[int]:
        """Serve the kinds of instances of a pool one after the other."""
        came, before = list(flow), list(kept)
        passed, fine = [0.0] * len(flow), [0.0] * len(flow)
        whole = [s for s in self.model.pools[p].stations if not self.model.stations[s].per_instance]
        limits = [self.capacity[s] for s in whole]
        saturated: set[int] = set()
        zones: dict[str, float] = {}
        loads: dict[str, float] = {}
        for part in self.parts[p]:
            zones[part.zone] = zones.get(part.zone, 0.0) + part.count
            loads[part.zone] = loads.get(part.zone, 0.0) + part.load
        given = self.model.pools[p].group.dispatch
        # Clients that stay give an instance more than its turns do.
        by_turns = given is not None and given.algorithm == "round_robin" and not given.sticky
        streams = self.streams
        left: list[tuple[dict[int, _Stream], float, list[float]]] = []
        for part in self.parts[p]:
            part.enter(self, p)
            # What leaves one of them never comes to another.
            self.streams = dict(streams)
            for s, limit in zip(whole, limits, strict=True):
                self.capacity[s] = limit * max(part.load, 1e-9)
            own, good = [x * part.load for x in came], list(before)
            self.beside = [x * (1 - part.load) for x in came]
            self.among = zones[part.zone]
            if by_turns:
                self.turns = turns_until(part.load / part.count / max(loads[part.zone], 1e-12))
            saturated.update(self._serve(p, own, good, length))
            part.leave(self, p)
            left.append((self.streams, part.count, own))
            for i, x in enumerate(own):
                passed[i] += x
                fine[i] += part.load * good[i]
        for s, limit in zip(whole, limits, strict=True):
            self.capacity[s] = limit
        self.beside, self.among, self.turns = [], 0.0, 0.0
        users = {a for found, *_ in left for a in found} if p + 1 < len(self.parts) else set()
        self.streams = {
            a: _side_by_side(
                [found.get(a) or _Stream(own[a], count, 1.0) for found, count, own in left]
            )
            for a in sorted(users)
        }
        flow[:], kept[:] = passed, fine
        merge(self, p, self.parts[p])
        return sorted(saturated)

    def _ask(self, p: int, offered: Sequence[float], flow: list[float]) -> None:
        """Let the callers that got this far ask for the actions that a pool works on."""
        stations = self.model.stations
        for j, runs in self.asked.items():
            if j in self.came:
                continue
            if self.actions[j].handler == p or any(
                j in stations[s].work for s in self.model.pools[p].stations
            ):
                flow[j] = offered[j] * runs.own + sum(
                    flow[i] * n * self._through(i, flow, j) for i, n in runs.by
                )
                self.came[j] = flow[j]

    def _through(self, i: int, flow: Sequence[float], until: int = -1) -> float:
        """Return the share of an action's requests that had an answer from all it waited for.

        With ``until`` only from those it waits for before that one, which it then asks.
        """
        out = 1.0
        for leg in self.actions[i].legs:
            if leg.awaits >= 0 and leg.awaits == until:
                break
            came = self.came.get(leg.awaits, 0.0)
            if came > 0:
                passed = flow[leg.awaits] / came * self._through(leg.awaits, flow)
                out *= 1 - min(leg.share, 1.0) * (1 - passed)
        return out

    def _hear(self, action: ActionModel, i: int, flow: list[float], kept: list[float]) -> None:
        """Pass on to an action what became of the work it waited for."""
        for leg in action.legs:
            came = self.came.get(leg.awaits, 0.0)
            if came > 0:
                share = min(leg.share, 1.0)
                kept[i] *= 1 - share * (1 - kept[leg.awaits])
                flow[i] *= max(0.0, 1 - share * (1 - flow[leg.awaits] / came))

    def _answered(self, i: int, action: ActionModel) -> ActionModel:
        """Return an action as those of its requests meet it that are answered.

        When a database refuses two queries of three, the requests that find their answer in the
        cache are all still answered, so fewer of the answers are ones that waited for it.
        """
        tied = [{s for s in (leg.station, leg.connections) if s >= 0} for leg in action.legs]
        full = {s for each in tied for s in each if self.lost[s] > 0}
        full = {s for s in full if self._meets(s, i) < 1}
        if not full:
            return action
        # A request that misses takes all the steps that follow a miss.
        both = list(zip(action.legs, tied, strict=True))
        after = {s for leg, each in both if leg.on_miss for s in each}
        legs = []
        for leg, each in both:
            share = leg.share
            for s in full & (each | after if leg.on_miss else each):
                share *= (1 - self.lost[s]) / (1 - self._meets(s, i) * self.lost[s])
            legs.append(replace(leg, share=share))
        return replace(action, legs=legs)

    def leg_times(self, i: int, legs: Sequence[int]) -> list[Beside]:
        """Return how long the requests of an action take for each of some legs."""
        now, action = self.met, self.seen[i]
        out = []
        for leg in (action.legs[n] for n in legs):
            mean = leg_moments(leg, self.model.stations, i, now)[0]
            kinds = [mean]
            if leg.awaits < 0 <= leg.station and now.busy[leg.station].apart:
                kinds = [
                    leg_moments(leg, self.model.stations, i, at)[0] for _, at in at_each(leg, now)
                ]
            low, high = min(kinds), max(kinds)
            older = (mean - low) / (high - low) if high > low else 1.0
            left = self._left_at(leg.station)
            out.append(Beside(leg.share, mean, older, low, high, left.instances, left.wobble))
        return out

    def _left_at(self, s: int) -> Left:
        """Return the older instances of a station's group with the longest queue, if any."""
        older = self.older[self.model.stations[s].pool] if s >= 0 else []
        return max(older, key=attrgetter("present"), default=Left(0.0, 0.0, 0.0))

    def _gone(self, p: int, flow: list[float], kept: list[float], part: float = 1.0) -> None:
        """Fail what needs a pool that is gone; one with limits does that by its limits.

        With ``part`` only that share of its instances is gone, and requests still go there.
        """
        for i, action in enumerate(self.actions):
            at_work = [s for s in self.model.pools[p].stations if i in self.model.stations[s].work]
            if at_work and part >= 1:
                continue
            need = max((leg.share for leg in action.legs if leg.pool == p), default=0.0)
            if part < 1:
                need = max([need, *(self._meets(s, i) for s in at_work)])
            fails = part * (1.0 if action.handler == p else min(need, 1.0))
            flow[i] *= 1 - fails
            kept[i] *= 1 - fails

    # Limits ----------------------------------------------------------------------------------

    def _demand(self, index: int, station: Station, flow: Sequence[float]) -> float:
        if self.warmth > 0:
            return sum(flow[a] * self.work_of(index, a) for a in station.work)
        return sum(flow[a] * units for a, units in station.work.items())

    def _refuse(
        self, index: int, station: Station, flow: list[float], kept: list[float], share: float
    ) -> None:
        """Let only ``share`` of the arriving work through."""
        self.lost[index] = 1 - share
        if share < 1:
            for a in station.work:
                if station.visits.get(a, 1.0) >= 1:
                    flow[a] *= share
                    kept[a] *= share
                else:  # only some of the requests meet this limit
                    hit = station.visits[a]
                    passed = 1 - hit * (1 - share)
                    flow[a] *= passed
                    kept[a] *= passed

    def _quota(
        self,
        index: int,
        station: Station,
        flow: list[float],
        kept: list[float],
        length: float | None,
    ) -> None:
        demand = self._demand(index, station, flow)
        count = self.ready[station.pool] if station.per_instance else 1.0
        sustained = self.capacity[index] * count * self._left(station)
        available = sustained
        if station.burst is not None and length is not None:
            available = min(station.burst.ceiling * count, sustained + self.credits[index] / length)
        self.use[index] = demand / sustained if sustained > 0 else math.inf
        share = 1.0 if demand <= available or demand <= 0 else available / demand
        if station.burst is not None and length is not None:
            left = self.credits[index] + (sustained - min(demand, available)) * length
            self.credits[index] = min(max(left, 0.0), self.capacity[index] * _seconds(station))
        self.used[index] = demand * share
        self._refuse(index, station, flow, kept, share)

    def _held_limit(
        self,
        index: int,
        station: Station,
        flow: list[float],
        kept: list[float],
        length: float | None,
    ) -> None:
        """Memory, connections and ports are held for as long as the request runs.

        With short requests that is their rate times their time. Where they wait longer than the
        step, or a queue behind the limit gets more than it can do, their number changes by those
        that come less those that end, and a full limit lets in as many as end. By the time alone,
        which is known only after the step, it would let in nobody and everybody in turn.
        """
        stays = comes = 0.0
        behind: dict[int, float] = {}
        for a, units in station.work.items():
            each, rest_s = units / self.at_rest[a] * 1000, self.at_rest[a] / 1000
            time_s, new = max(self.inside[a] / 1000, rest_s), flow[a]
            if length is not None and new > 0:
                there, over, fullest = self._behind_a_limit(a, flow)
                behind[fullest] = max(behind.get(fullest, 0.0), over)
                if over > 1 or time_s > length:
                    ends = new / max(over, 1e-9) * length
                    stays += max(there - ends, -new * length) * each
                    comes += new * (length + rest_s) * each
                    continue
            comes += new * time_s * each
        count = self.ready[station.pool] if station.per_instance else 1.0
        room = self.capacity[index] * count * self._left(station)
        held = stays + comes
        self.use[index] = held / room if room > 0 else math.inf
        self.used[index] = min(held, room)
        share = 1.0 if held <= room or comes <= 0 else min(max(room - stays, 0.0) / comes, 1.0)
        if share < 1:  # what fills it is never asked for more than it can do from here on
            for s, over in behind.items():
                self.needed[s] = max(self.needed.get(s, 0.0), over)
        self._refuse(index, station, flow, kept, share)

    def _behind_a_limit(self, action: int, flow: Sequence[float]) -> tuple[float, float, int]:
        """Return how many requests of an action are in its queues, and the use of the fullest.

        The last figure is the station that is the fullest; -1 when there is none.
        """
        there = over = 0.0
        fullest = -1
        for s in {leg.station for leg in self.actions[action].legs if leg.station >= 0}:
            station = self.model.stations[s]
            if station.kind != "queue":
                continue
            count = self.ready[station.pool] if station.per_instance else 1.0
            work, room = self._demand(s, station, flow), self.capacity[s] * self._left(station)
            use = work / (room * count) if room > 0 else math.inf
            if use > over:
                over, fullest = use, s
            mine = flow[action] * self.work_of(s, action) / work if work > 0 else 1.0
            there += max(self.level[s], self.crowd[station.pool]) * count * mine
        return there, over, fullest

    # Instances --------------------------------------------------------------------------------

    def split(self, p: int, shares: Sequence[Share], fresh: Mapping[int, float]) -> None:
        """Divide a pool into kinds of instances that get other shares of its requests.

        Args:
            p: The pool.
            shares: Its kinds; a single one when all are alike again.
            fresh: What a new instance has of burst credits, by station.
        """
        if len(shares) > 1:
            self.parts[p] = divide(self, p, shares, fresh)
            self.ready[p] = max(sum(share.count for share in shares), 1e-9)
            return
        if self.parts[p]:  # each has the average of all from here on
            merge(self, p, self.parts[p])
            for s in self.model.pools[p].stations:
                self.busy[s].apart = ()
            self.parts[p] = []
        self.resize(p, shares[0].count)

    def split_at_rest(self) -> None:
        """Divide the pools whose instances never get the same share."""
        for p, pool in enumerate(self.model.pools):
            shares = at_rest(pool.group.dispatch, self.ready[p], self.model.rate_at(p))
            if len(shares) > 1:
                self.split(p, shares, {})

    def cpu_of_oldest(self, p: int, count: float) -> float:
        """Return the units a second that the CPU of one of the oldest instances of a pool does.

        New instances have no backlog to work off, and get less while clients stay with the
        others, so the average of all says little about the first ones.
        """
        cpu, ready = self.model.pools[p].cpu, self.ready[p]
        if cpu is None:
            return 0.0
        if count >= ready or ready <= 0:
            return self.used[cpu] / max(ready, 1e-9)
        if not self.parts[p]:
            return (self.used[cpu] - self.ahead[p]) / ready + self.ahead[p] / count
        used, left = 0.0, count
        for part in sorted(self.parts[p], key=lambda part: part.age):
            taken = min(part.count, left)
            used += part.stations["used"][cpu] * taken / part.count
            left -= taken
            if left <= 0:
                break
        return used / count

    def _hand(self, p: int) -> Hand | None:
        """Return how requests reach the instances of a pool; None for at random."""
        given = self.model.pools[p].group.dispatch
        instances = self.among or self.ready[p]
        if given is None or self.model.pools[p].backlog_only or instances <= 1:
            return None
        if given.algorithm in ("random", "hash"):
            return None
        share = 1.0
        if given.sticky > 0:  # the requests of a client follow it, so they come at random
            share = self.picked[p]
            if share < _FEW_PICKED:
                return None
        nodes = given.balancers
        if not given.cross_zone and len(given.zones) > 1:  # each looks after its own zone
            nodes = max(round(nodes / len(given.zones)), 1)
            if not self.parts[p]:
                instances /= len(given.zones)
        return Hand(given.algorithm, instances, nodes, share, self.turns)

    def resize(self, p: int, ready: float) -> None:
        """Change how many instances of a pool serve."""
        before, pool = self.ready[p], self.model.pools[p]
        if ready == before:
            return
        elastic = pool.group.elastic
        grows = elastic is not None and elastic.kind == "acu"  # one server that gets larger
        if ready > before and pool.cpu is not None and not pool.backlog_only and not grows:
            self._leave_behind(p, before)
        elif self.older[p]:  # the requests of an instance that stops go to the others
            self._even_out(p)
        ratio = before / ready if ready > 0 else 1.0
        for s in pool.stations:
            if self.model.stations[s].per_instance:
                self.level[s] *= ratio
        self.crowd[p] *= ratio
        self.ready[p] = max(ready, 1e-9)

    def _leave_behind(self, p: int, before: float) -> None:
        """Keep a backlog at the instances it waits at when others join."""
        pool = self.model.pools[p]
        cpu = pool.cpu if pool.cpu is not None else 0
        workers = pool.workers is not None
        there = self.crowd if workers else self.level
        at = p if workers else cpu
        usual = pool.workers or in_system(self.model.stations[cpu].servers, _usual(1.0))
        if there[at] <= usual:
            return
        newest = before - sum(one.instances for one in self.older[p])
        wobble = self.door_wobble[p] if workers else self.wobble[cpu]
        self.older[p].append(Left(newest, there[at], wobble))
        there[at] = 0.0
        self.level[cpu] = 0.0

    def _even_out(self, p: int) -> None:
        """Forget which instances have the longer queues; each has the average of all."""
        pool, total = self.model.pools[p], self.ready[p]
        there, at = (self.crowd, p) if pool.workers is not None else (self.level, pool.cpu or 0)
        newest = total - sum(one.instances for one in self.older[p])
        waiting = sum(one.instances * one.present for one in self.older[p])
        there[at] = (waiting + max(newest, 0.0) * there[at]) / total
        self.older[p] = []

    def _work_off(
        self,
        p: int,
        users: Mapping[int, float],
        kept: list[float],
        move: Callable[[float, float], Moved],
        hold: Callable[[float, float], tuple[float, float, float]],
        newest: _Queue,
    ) -> tuple[float, float]:
        """Let the queues of the older instances go their own way.

        Every instance gets as many requests, whatever waits at it. What was worked out for the
        newest holds for all; this is by how much the older ones differ.

        Args:
            p: The pool.
            users: The chance that a request of each action is in its queue.
            kept: Share of the events that did not fail, by action.
            move: Moves a queue over the step, given how much of it is chance.
            hold: Applies the limits to its length and what it refused.
            newest: The queue of the newest instances.

        Returns:
            Requests finished per second in all beyond those of the newest, and how much longer
            an average arrival waits, in milliseconds.
        """
        total = self.ready[p]
        self.behind[p] = ()
        rest = max(total - sum(one.instances for one in self.older[p]), 0.0)
        extra = refused = 0.0
        let_in = [(rest * (1 - newest.lost), newest.present)]
        still: list[Left] = []
        for count, before, wobbled in self.older[p]:
            moved = move(before, wobbled)
            present, lost, failed = hold(moved.present, moved.refused)
            extra += count * (moved.use * newest.full - newest.finished)
            refused += count / total * (failed - newest.failed)
            let_in.append((count * (1 - lost), present))
            still.append(Left(count, present, 1.0 if moved.wobble is None else moved.wobble))
        for a, meets in users.items():
            kept[a] *= max(1 - meets * refused / max(1 - newest.failed, 1e-9), 0.0)
        arrivals = sum(n for n, _ in let_in)
        later_ms = 0.0
        if arrivals > 0:
            average = sum(n * there for n, there in let_in) / arrivals
            later_ms = (average - newest.present) / newest.full * 1000
            self.behind[p] = tuple(
                (n / arrivals, (there - newest.present) / newest.full * 1000)
                for n, there in let_in[1:]
            )
        apart = max(_ALIKE * max(one.present for one in still), 1.0)
        self.older[p] = _alike([x for x in still if abs(x.present - newest.present) > apart], apart)
        return extra, later_ms

    # Queues ----------------------------------------------------------------------------------

    def _speed(self, index: int, station: Station, length: float | None) -> tuple[float, float]:
        """Return the capacity per instance now, and the one that lasts for ever."""
        full = self.capacity[index] * self._left(station)
        burst = station.burst
        if burst is None:
            return full, full
        lasting = burst.baseline * self._left(station)
        if station.unlimited:
            return full, lasting
        if length is None:
            return (full if self.credits[index] > 0 else lasting), lasting
        return min(full, lasting + self.credits[index] / length), lasting

    def _left(self, station: Station) -> float:
        """Return the share of its capacity that an event leaves one instance of a station."""
        left = self.speed if station.per_instance else self.factor
        return left[station.pool]

    def _spend(
        self, index: int, station: Station, count: float, used: float, lasting: float, length: float
    ) -> None:
        """Move the credits by what was used beyond, or left of, the baseline."""
        if station.burst is None:
            return
        left = self.credits[index] + (lasting - used) * length
        self.surplus[index] = -left * count if left < 0 and station.unlimited else 0.0
        self.credits[index] = min(max(left, 0.0), station.burst.credits)

    def _gaps(
        self,
        users: Sequence[int],
        station: Station,
        flow: Sequence[float],
        use: float,
        count: float,
        hand: Hand | None,
    ) -> float:
        """Return how uneven the arrivals at one instance are (1 is random)."""
        in_turn = hand is not None and hand.algorithm == "round_robin"
        if not self.streams and self.arrival_scv == 1.0 and not in_turn:
            return 1.0
        if hand is not None and in_turn and not self.streams and self.arrival_scv == 1.0:
            return _in_turn(1.0, hand, use)  # random requests are random in every part of them
        found: dict[int, tuple[_Stream, float]] = {}
        outside: _Stream | None = None
        for a in users:
            stream = self.streams.get(a)
            if stream is None:
                outside = stream = outside or _Stream(sum(flow), 1.0, self.arrival_scv)
            before = found.get(id(stream), (stream, 0.0))[1]
            found[id(stream)] = (stream, before + flow[a] * min(station.visits.get(a, 1.0), 1.0))
        streams: list[tuple[float, float, float]] = []
        for stream, rate in found.values():
            # Picking requests at random out of a stream makes what is left more random.
            part = min(rate / max(stream.rate, 1e-12), 1.0)
            if in_turn:
                streams.append((rate, part * stream.seen(use) + 1 - part, max(stream.sources, 1.0)))
                continue
            part /= max(count, 1.0)
            streams.append((rate, part * stream.seen(use) + 1 - part, max(stream.sources, 1.0)))
        if hand is not None and in_turn:
            return _in_turn(merged(streams, use), hand, use)
        return merged(streams, use)

    def _leave(
        self,
        users: Sequence[int],
        station: Station,
        flow: Sequence[float],
        use: float,
        gaps: float,
        spread: float,
        count: float,
    ) -> None:
        """Note how uneven the requests of a queue are when they go on from it."""
        own = 1.0 if station.order == "shared" else spread
        if own == gaps == 1.0 and not self.streams:
            return
        rate = sum(flow[a] for a in users)
        stream = _Stream(rate, count, gaps, own, use, station.servers)
        for a in users:
            self.streams[a] = stream

    def _hold_work(self, index: int, flow: Sequence[float]) -> tuple[float, float, float]:
        """Return the visits, average and variation of holding a pooled connection."""
        visits = total = square = 0.0
        for a, holds in enumerate(self.held):
            mean, variance = holds.get(index, (0.0, 0.0))
            if mean > 0 and flow[a] > 0:
                visits += flow[a] * self._meets(index, a)
                total += flow[a] * mean
                square += flow[a] * (variance + mean * mean)
        if visits <= 0 or total <= 0:
            return 0.0, 0.0, 1.0
        average = total / visits
        return visits, average, max(0.0, square / visits / (average * average) - 1)

    def _queue(
        self,
        index: int,
        station: Station,
        pool: Pool,
        flow: list[float],
        kept: list[float],
        length: float | None,
    ) -> bool:
        """Serve work that takes turns; return whether it is over capacity for good."""
        busy = self.busy[index]
        pooled = station.dimension == _CONNECTIONS
        if pooled:
            users = [a for a, holds in enumerate(self.held) if index in holds]
            visits, mean, spread = self._hold_work(index, flow)
        else:
            users = list(station.work)
            visits, mean, spread = station.mixed(flow)
            if self.warmth > 0 and visits > 0:
                # A cache that misses more often asks more often, not for more at once.
                usual = visits * mean
                visits *= self._demand(index, station, flow) / usual if usual else 1.0
        count = self.ready[station.pool] if station.per_instance else 1.0
        speed, lasting = self._speed(index, station, length)
        if visits <= 0 and self.level[index] <= 0:
            self.use[index] = busy.chance = busy.wait_ms = busy.stretch = busy.use = 0.0
            busy.backlog_ms = busy.certain = 0.0
            self.used[index] = self.lost[index] = 0.0
            if length is not None:
                self._spend(index, station, count, 0.0, lasting, length)
            return False
        if mean <= 0:
            mean = 1e-9
        if pooled:
            behind = self._behind(station.pool, users, flow, visits, pool.cpu, length, index)
            if behind:
                return self._pooled(index, station, pool, users, behind, flow, kept, length)
        servers = station.servers
        arriving = visits / count
        full = speed / mean if speed > 0 else 0.0
        demanded = arriving / full if full > 0 else math.inf
        there = self.capacity[index] * count * self._left(station)
        self.use[index] = visits * mean / there if there > 0 else math.inf
        self.use[index] *= self.pressed.get(index, 1.0)
        self.use[index] = max(self.use[index], self.needed.get(index, 0.0))
        hand = self._hand(station.pool) if station.per_instance else None
        gaps = self._gaps(users, station, flow, demanded, count, hand)
        sliced = station.order in ("sliced", "looped") and speed > 0
        if station.order == "shared":
            spreads = (gaps + spread) / (1 + spread)
        else:
            spreads = (gaps + spread) / 2
            busy.wait_scv = wait_scv(demanded, spread)
            busy.wait_shape = None
        # An event, or CPU credits that are gone, make the work itself take longer.
        slowed = self.slowed[index] = self.capacity[index] / speed if speed > 0 else 1.0
        busy.residual_ms = slowed * mean * servers / self.capacity[index] * 1000 * (1 + spread) / 2
        level = partial(in_system, servers, spread=spreads)
        together = self._at_once(users, flow)
        if together > 1:
            crowd = Workers(tuple(k / servers for k in range(1, servers + 1)), together)
            level = partial(_level_at_once, crowd, (together - 1 + 2 * spreads) / (together + 1))
        if sliced:
            level = partial(_sliced_level, station.order, speed / 1000, mean / 1000, spread, None)
        if together != 1:
            hand = None
        looks = hand is not None and hand.looks
        line = None
        if station.order == "in_order" and together == 1 and not pooled:
            kinds = station.kinds(flow)
            if (mix := split(kinds)) is not None:
                # With a balancer that looks, a heavy request holds one CPU of all instances.
                beside = servers * max(round(count), 1) if looks else servers
                level = partial(_level_in_line, servers, mix, spreads, beside)
                line = line_for(beside, mix, min(demanded, 0.999), kinds if beside == 1 else ())
        against: Compared | Regular | None = None
        if hand is not None and looks:
            rates = of_servers(max(round(speed / 1000), 1) if sliced else servers)
            against = compared(rates, hand, min(demanded, 0.999))
            if sliced:
                level = partial(_sliced_level, station.order, speed / 1000, mean / 1000, spread,
                                partial(compared, rates, hand))  # fmt: skip
            else:
                level = partial(_level_handed, level, float(servers), rates, hand)
        elif hand is not None and gaps < 1:
            even = partial(_evenly, gaps, spread, servers, station.order == "shared", sliced)
            against = even(min(demanded, 0.999))
            if sliced:
                level = partial(_sliced_level, station.order, speed / 1000, mean / 1000, spread,
                                partial(_turning, even, against))  # fmt: skip
            else:
                level = partial(_level_in_turn, level, float(servers), even, against)
        over = False
        room = _room(pool, servers)
        refused, wobble = 0.0, None
        if length is None:
            over = demanded >= 1
            present, share_used = (0.0 if over else level(demanded)), min(demanded, 1.0)
        elif (
            demanded < _QUIET
            and _settles(demanded, full * length, spreads)
            and self.level[index] <= level(_QUIET)
        ):
            present, share_used = level(demanded), demanded
            if room < math.inf:
                waits = erlang_c(servers, demanded)
                refused = arriving * refused_at_rest(waits, demanded, room - servers)
        else:
            present, share_used, refused, wobble = settle(
                level, self.level[index], arriving, full, length, room, self.wobble[index]
            )
        if together > 1 and wobble is None:
            wobble = 1.0  # what came together is no backlog
        self.wobble[index] = 1.0 if wobble is None else wobble
        finished = share_used * full
        dropped = failed = 0.0
        if length is not None and not pool.backlog_only:
            queue = (arriving, full, servers, length, pool)
            hold = partial(self._held_back, *queue, min(self.at_rest[a] for a in users))
            met = {a: self._meets(index, a) for a in users}
            present, dropped, failed = self._give_up(met, kept, hold, present, refused)
        if index in self.bounded:
            present = min(present, self.bounded[index][2])
        self.level[index] = present
        self.lost[index] = dropped
        self._leave(users, station, flow, min(demanded, 1.0), gaps, spread, count)
        if sliced and not over and finished > 0:
            self._stands(busy, station.order, speed / 1000, mean / 1000, spread, present,
                         share_used, demanded, against)  # fmt: skip
        else:
            self._waits(busy, station, present, share_used, finished, full, spreads, over, demanded,
                        wobble, slowed, level, line, against)  # fmt: skip
        if index in self.bounded and not over:
            # Its callers have only so many workers, so its queue cannot grow past them.
            wait_ms, stretch, _, settling = self.bounded[index]
            later_ms = self._longer_ms(index, mean * servers / self.capacity[index] * 1000)
            aside_ms = 0.0 if station.order == "shared" else later_ms
            if settling is not None:
                # Most of the queue is held back before this station, so only the queue of both
                # together knows how long it is.
                busy.wait_ms = wait_ms * settling / busy.chance
                busy.backlog_ms = wait_ms * (1 - settling) + aside_ms
                busy.stretch = stretch + slowed - 1
                busy.certain = stretch * (1 - settling) + slowed - 1
            elif wait_ms + aside_ms < busy.mean_ms:
                busy.wait_ms, busy.backlog_ms = wait_ms / busy.chance, aside_ms
                busy.stretch, busy.certain = stretch + slowed - 1, slowed - 1
        self.used[index] = finished * mean * count
        if length is not None:
            extra = 0.0
            if index == pool.cpu:
                self.ahead[station.pool] = 0.0
                self.behind[station.pool] = busy.apart = ()
            if index == pool.cpu and self.older[station.pool] and full > 0:
                move = partial(_moved, level, arriving, full, length, room)
                newest = _Queue(present, finished, full, dropped, failed)
                extra, ahead = self._work_off(station.pool, met, kept, move, hold, newest)
                self.used[index] += extra * mean
                self.ahead[station.pool] = extra * mean
                fresh, each = replace(busy), full / 1000 / servers
                _wait_longer(busy, ahead, each)
                if found := self.behind[station.pool]:
                    rest = 1 - math.fsum(share for share, _ in found)
                    busy.apart = ((rest, fresh), *(
                        (share, _wait_longer(replace(fresh), ms, each)) for share, ms in found
                    ))  # fmt: skip
            self._spend(index, station, count, self.used[index] / count, lasting, length)
            # More than arrives passes while a backlog is worked off.
            passed = finished / arriving if arriving > 0 else 1.0
            passed += extra / visits if visits > 0 else 0.0
            self._pass_on(index, users, flow, passed)
        elif over:
            self._pass_on(index, users, flow, 1 / demanded)
        return over

    def _pooled(
        self,
        index: int,
        station: Station,
        pool: Pool,
        users: Sequence[int],
        behind: dict[int, tuple[float, float]],
        flow: list[float],
        kept: list[float],
        length: float | None,
    ) -> bool:
        """Serve a connection pool with a busy service behind it.

        The service never gets more requests than there are connections, so its queue and the
        pool are one closed network, as with workers.
        """
        visits = sum(flow[a] * self._meets(index, a) for a in users)
        count = self.ready[station.pool]
        waiting_ms = 0.0
        for a in users:
            for leg in self.actions[a].legs:
                if leg.connections == index:
                    slower = self.slower[leg.pool] if leg.pool >= 0 else 1.0
                    waiting_ms += flow[a] / visits * leg.share * leg.base_ms * slower
        arriving = visits / count
        inside, _, waiting_ms, _ = self._network(
            behind, station.servers, [], waiting_ms, arriving, count
        )
        full = inside.full_rate
        demanded = arriving / full if full > 0 else math.inf
        over = length is None and demanded >= 1
        present, used, refused, wobble = self._level(
            inside,
            full,
            demanded,
            self.level[index],
            arriving,
            length,
            _room(pool, station.servers),
            self.wobble[index],
        )
        dropped = 0.0
        if length is not None and not pool.backlog_only:
            queue = (arriving, full, station.servers, length, pool)
            hold = partial(self._held_back, *queue, min(self.at_rest[a] for a in users))
            met = {a: self._meets(index, a) for a in users}
            present, dropped, _ = self._give_up(met, kept, hold, present, refused)
        finished = used * full
        _, within, taken = inside.at(used)
        if wobble is not None:
            within, taken = inside.holding(present, wobble)
        self.wobble[index] = 1.0 if wobble is None else wobble
        usually, held, _ = inside.at(_usual(demanded))
        busy, each_ms = self.busy[index], 1000 / finished if finished > 0 else 0.0
        outside = max(0.0, present - within)
        random = min(outside, max(0.0, usually - held))
        if wobble is not None:
            random = outside * wobble
        busy.use, busy.chance = used, max(taken, 1e-12)
        busy.wait_ms = random * each_ms / busy.chance
        busy.backlog_ms = (outside - random) * each_ms
        if over:
            busy.chance, busy.wait_ms = 1.0, _LONGEST_MS
        self.level[index], self.lost[index], self.use[index] = present, dropped, demanded
        self.used[index] = within * 1000 * count
        queued = within * each_ms - waiting_ms - sum(own for own, _ in behind.values())
        customers = station.servers * count
        self._share_wait(None, 0.0, behind, max(queued, 0.0), users, customers, wobble)
        self._press(behind, full * count, demanded)
        passed = 1 / demanded if over else 1.0
        if length is not None:
            passed = finished / arriving if arriving > 0 else 1.0
        self._pass_on(index, users, flow, passed)
        return over

    @staticmethod
    def _level(
        inside: Workers,
        full: float,
        demanded: float,
        before: float,
        arriving: float,
        length: float | None,
        room: float,
        wobbled: float,
    ) -> Moved:
        """Move the requests in and before a closed network that finishes ``full`` a second."""
        if length is None:
            return Moved(0.0, 1.0) if demanded >= 1 else Moved(inside.at(demanded)[0], demanded)
        if (
            demanded < _QUIET
            and _settles(demanded, full * length)
            and before <= inside.at(_QUIET)[0]
        ):
            present, _, taken = inside.at(demanded)
            if room == math.inf:
                return Moved(present, demanded)
            waiting = max(room - len(inside.rates), 0.0)
            lost = arriving * refused_at_rest(taken, demanded, waiting)
            return Moved(present, demanded, lost)
        return settle(lambda x: inside.at(x)[0], before, arriving, full, length, room, wobbled)

    def _at_once(self, users: Sequence[int], flow: Sequence[float]) -> int:
        """Return how many requests come at the same moment, on average over the requests."""
        if all(self.alone[a] for a in users):
            return 1
        total = sum(flow[a] for a in users)
        if total <= 0:
            return 1
        return max(1, round(sum(flow[a] * self.actions[a].together for a in users) / total))

    def _network(
        self,
        behind: dict[int, tuple[float, float]],
        places: int,
        stations: list[Server],
        waiting_ms: float,
        arriving: float,
        count: float,
        spread: float = 1.0,
        load: float = 0.0,
    ) -> tuple[Workers, Workers, float, list[_Place]]:
        """Return the closed network of a pool's places, what is left of plain waiting, its parts.

        The network comes twice: with the spread of the CPU time, and as if that time were
        exponential.

        Args:
            behind: The services behind the pool.
            places: Requests one instance takes at once.
            stations: The CPU of an instance, if it counts.
            waiting_ms: What a request waits for in all.
            arriving: Requests a second at one instance.
            count: The instances.
            spread: Squared coefficient of variation of the CPU time, when it is in order.
            load: The share of the CPU that work from elsewhere needs.
        """
        first = len(stations)
        loads = [load] * first
        owners = [-1] * first
        shared: list[int] = []
        for s, (own_ms, taken) in behind.items():
            waiting_ms -= own_ms / self.slowed[s]
            station = self.model.stations[s]
            copies = 1
            if station.dimension != _CONNECTIONS:
                copies = max(1, round(self.ready[station.pool]) if station.per_instance else 1)
            # A request goes to one of the copies of a service, not to whichever is free.
            apart = min(copies, _APART)
            servers = max(1, round(station.servers * copies / apart))
            here = range(len(stations), len(stations) + apart)
            stations += [(servers, own_ms / 1000 / apart)] * apart
            loads += [taken] * apart
            owners += [s] * apart
            if station.dimension != _CONNECTIONS:
                shared += here
        waiting_ms = max(waiting_ms, 0.0)
        others = [0.0] * len(stations)
        if count > 1 and shared:
            # Every instance has requests at the service. They are there whatever this one does,
            # but there are never more of them than the other instances let in.
            many = [(max(1, round(n * count)), t) for n, t in stations[:first]] + stations[first:]
            before, there = -1, 0.0
            for position in shared:
                if before < 0 or stations[position] != stations[before]:
                    there = crowd_behind(
                        round(places * count),
                        many,
                        waiting_ms / 1000,
                        position,
                        arriving * count,
                        loads,
                    )
                others[position] = there * (1 - 1 / count)
                before = position
        plain = Workers.of(places, stations, waiting_ms / 1000, 1.0, others, loads)
        inside = plain
        if abs(spread - 1) >= 0.05:
            inside = Workers.of(places, stations, waiting_ms / 1000, spread, others, loads)
        parts = [_Place(*part) for part in zip(owners, stations, others, loads, strict=True)]
        return inside, plain, waiting_ms, parts

    def _press(self, behind: dict[int, tuple[float, float]], full: float, demanded: float) -> None:
        """Let a service that fills the pool before it show the whole demand as its use.

        The pool holds requests back, so the service itself is never more than full.
        """
        if demanded <= 1:
            return
        for s, (own_ms, _) in behind.items():
            station = self.model.stations[s]
            count = self.ready[station.pool] if station.per_instance else 1.0
            if full * own_ms / 1000 / (station.servers * count) > _FILLS:
                self.pressed[s] = max(self.pressed.get(s, 1.0), demanded)

    def _with_awaited(self, here: Sequence[int]) -> set[int]:
        """Return some actions and those they wait for whose queues their own workers fill."""
        return {*here, *(j for i in here for j in self.within[i])}

    def _beyond(self, j: int, handler: int) -> float:
        """Return the queueing in an awaited action that is no part of its caller's network."""
        reply, action = self.replies[j], self.actions[j]
        if not any(j in within for within in self.within):
            return max(reply.mean - reply.rest, 0.0)
        out = 0.0
        for leg in action.legs:
            if leg.awaits >= 0:
                out += leg.share * leg.visits * self._beyond(leg.awaits, handler)
            elif leg.station >= 0 and not self._closed(leg.station, handler):
                out += leg.share * leg.visits * self._waited_ms(leg.station, j)
        return out

    def _give_up(
        self,
        users: Mapping[int, float],
        kept: list[float],
        hold: Callable[[float, float], tuple[float, float, float]],
        present: float,
        refused: float,
    ) -> tuple[float, float, float]:
        """Apply a queue's limits to it, and count what they fail.

        ``users`` holds the chance that a request of each action is in this queue. The rest is
        that of :meth:`_held_back`, which ``hold`` is.
        """
        held, lost, failed = hold(present, refused)
        if lost > _SHEDS or held < present:
            self.shed.update(users)
        for a, meets in users.items():
            kept[a] *= 1 - meets * failed
        return held, lost, failed

    def _held_back(
        self,
        arriving: float,
        full: float,
        servers: int,
        length: float,
        pool: Pool,
        rest_ms: float,
        present: float,
        refused: float,
    ) -> tuple[float, float, float]:
        """Apply a queue's limit and the callers' patience to a queue that has grown.

        Requests ``refused`` a second met a queue that was full at that moment, by chance or
        because it nearly always is.

        The queue holds as many requests as can still be answered in time (or its own limit
        when that is less) and refuses the rest. An application that goes on working on
        requests whose caller has gone has no such bound: its queue grows, and once the wait
        is longer than anyone's patience every answer is wasted.

        Returns:
            Its length, the share of what comes that is not let in, and the share that fails.
        """
        in_time = max(max(self.patience_s - rest_ms / 1000, 0.0) * full, servers)
        limited = pool.queue_limit is not None
        most = min(in_time, (pool.queue_limit or 0.0) + servers) if limited else in_time
        lost = min(refused / arriving, 1.0) if arriving > 0 else 0.0
        if present <= most:
            return present, lost, lost
        if self.model.clients.abandoned_work and not (limited and most < in_time):
            return present, lost, 1.0
        gone = min(1.0, (present - most) / (arriving * length)) if arriving > 0 else 1.0
        lost = 1 - (1 - lost) * (1 - gone)
        return most, lost, lost

    @staticmethod
    def _waits(
        busy: Busy,
        station: Station,
        present: float,
        used: float,
        finished: float,
        full: float,
        spread: float,
        over: bool,
        demanded: float,
        wobble: float | None = None,
        slowed: float = 1.0,
        level: Callable[[float], float] | None = None,
        line: Line | None = None,
        against: Compared | Regular | None = None,
    ) -> None:
        """Turn a queue's length into the wait of one visit.

        With ``line`` and ``level`` the pieces of work are of unlike sizes and served in order.
        ``against`` compares the queue with that of requests handed out at random.
        """
        servers = station.servers
        busy.use = used
        busy.backlog_ms = 0.0
        if finished <= 0 and demanded <= 0 and not over:  # nobody comes, so nobody waits
            busy.chance, busy.wait_ms = 1e-12, 0.0
            busy.stretch = busy.certain = slowed - 1
            return
        if over or finished <= 0:
            busy.chance, busy.wait_ms = 1.0, _LONGEST_MS
            busy.stretch, busy.certain = _LONGEST_MS, 0.0
            return
        waiting = max(0.0, present - servers * used)
        usual = _usual(demanded)
        settled = (
            in_system(servers, usual, spread)
            if level is None or (line is None and against is None)
            else level(usual)
        )
        random = min(waiting, max(0.0, settled - servers * usual))
        if wobble is not None:
            random = waiting * wobble
        busy.chance = max(erlang_c(servers, used), 1e-12)
        if line is not None:
            busy.chance = min(busy.chance * line.chance, 1.0)
            busy.wait_scv, busy.wait_shape = line.scv, line.shape
        if against is not None:
            busy.chance = max(busy.chance * against.chance, 1e-12)
            if isinstance(against, Compared):
                busy.wait_scv *= against.scv
        busy.wait_ms = random / finished * 1000 / busy.chance
        busy.backlog_ms = (waiting - random) / finished * 1000
        each_ms = servers / full * 1000 / slowed
        busy.stretch = busy.certain = slowed - 1
        if each_ms > 0:
            busy.stretch += waiting / finished * 1000 / each_ms
            busy.certain += (waiting - random) / finished * 1000 / each_ms
        if station.order != "shared":
            busy.backlog_ms += (slowed - 1) * each_ms

    @staticmethod
    def _stands(
        busy: Busy, order: Order, limit: float, work: float, spread: float, present: float,
        used: float, demanded: float, against: Compared | Regular | None = None,
    ) -> None:  # fmt: skip
        """Turn a queue's length into the time a container with a CPU limit stands still."""
        usual = _usual(demanded)
        found = _standstill(order, limit, work, spread, usual)
        finished = used * limit / work
        waiting = max(0.0, present - used * limit)
        delay = _held_up(found, limit, work, spread, usual, against)
        random = min(waiting, usual * limit / work * delay) / finished * 1000
        busy.use, busy.chance, busy.wait_ms = used, 1.0, random
        busy.pauses = _pauses(found, limit, work * 1000, spread, usual, random)
        busy.backlog_ms = waiting / finished * 1000 - random
        busy.stretch, busy.certain = waiting / (used * limit), 0.0

    # Workers and functions -------------------------------------------------------------------

    def _workers(
        self, p: int, pool: Pool, flow: list[float], kept: list[float], length: float | None
    ) -> bool:
        """Serve a pool whose instances take only so many requests at once."""
        here = [i for i, a in enumerate(self.actions) if a.handler == p]
        total = sum(flow[i] for i in here)
        count = self.ready[p]
        cpu = pool.cpu
        cpu_ms = waiting_ms = 0.0
        speed, lasting = math.inf, 0.0
        if cpu is not None:
            speed, lasting = self._speed(cpu, self.model.stations[cpu], length)
        # Work from a queue goes to whoever is free, so all instances serve one line together.
        # Requests a balancer hands out wait at the instance they were given to.
        together = _together(pool, count)
        speed, count = speed * together, count / together
        for i in here:
            own = self.work_of(cpu, i) if cpu is not None else 0.0
            share = flow[i] / total if total > 0 else 1 / len(here)
            cpu_ms += share * own
            waiting_ms += share * max(0.0, self._away(i, cpu))
        behind = self._behind(p, here, flow, total, cpu, length)
        waiting_ms += self._narrowest(p, here, flow, total, behind)
        stations: list[Server] = []
        stretch = 1.0
        if cpu is not None and speed > 0:
            servers = max(1, -int(-speed // 1000))
            stretch = servers * 1000 / speed
            stations.append((servers, cpu_ms / 1000))
        rest_ms = 0.0
        if cpu is not None and speed > 0:
            # Work that comes to this CPU without taking one of its places.
            station = self.model.stations[cpu]
            rest_ms = sum(flow[a] * self.work_of(cpu, a) for a in station.work if a not in here)
            rest_ms /= count
            if stretch > 1.01 and station.order == "sliced" and rest_ms <= 0:
                # A limit of 1.5 CPUs doesn't slow the only request there is.
                stations[0] = (speed / 1000, cpu_ms / 1000)
            elif stretch > 1.01:  # part of a CPU: it runs at full speed, then has to pause
                stations[0] = (stations[0][0], cpu_ms * stretch / 1000)
        places = int(pool.workers or 1) * together
        spread, in_order = self._worker_spread(cpu, flow)
        arriving = total / count
        hand = self._hand(p)
        inside, plain, waiting_ms, parts = self._network(
            behind, places, stations, waiting_ms, arriving, count, 2 * spread - self.arrival_scv
            if in_order else 1.0, rest_ms / speed if speed > 0 else 0.0,
        )  # fmt: skip
        # A balancer spreads what comes together over the instances; a queue hands it to all.
        at_once = max(1, round(self._at_once(here, flow) / count))
        if at_once > 1:
            inside, plain = replace(inside, together=at_once), replace(plain, together=at_once)
        if hand is not None and at_once == 1:
            inside, plain = self._handed(hand, (inside, plain), arriving)
        batch = pool.group.batch if pool.backlog_only else 1
        singly = inside
        if batch > 1:
            inside = replace(inside, batch=batch)
        # Instances that an event has stopped finish nothing, whatever work they hold.
        full = inside.full_rate if cpu is None or speed > 0 else 0.0
        demanded = arriving / full if full > 0 else math.inf
        self.worker_use[p] = demanded if arriving > 0 else 0.0
        over = length is None and demanded >= 1
        present, used, refused, wobble = self._level(
            inside,
            full,
            demanded,
            self.crowd[p] * together,
            arriving,
            length,
            _room(pool, places),
            self.door_wobble[p],
        )
        dropped = failed = 0.0
        finished = used * full
        met = dict.fromkeys(here, 1.0)
        hold = None
        if length is not None and not pool.backlog_only and here:
            # The older instances work their queues off also when nothing comes any more.
            queue = (arriving, full, places, length, pool)
            hold = partial(self._held_back, *queue, min(self.at_rest[a] for a in here))
            if total > 0:
                present, dropped, failed = self._give_up(met, kept, hold, present, refused)
        self._press(behind, full * count, demanded)
        self.crowd[p] = present / together
        _, within, taken = inside.at(used)
        if wobble is not None:
            within, taken = inside.holding(present, wobble)
        self.door_wobble[p] = 1.0 if wobble is None else wobble
        if cpu is not None:
            self.wobble[cpu] = self.door_wobble[p]
        self.occupied[p] = 1.0 if over else min(within / places, 1.0)
        extra = ahead = 0.0
        self.behind[p] = ()
        if self.older[p] and full > 0 and length is not None and hold is not None:
            room = _room(pool, places)
            move = partial(_let_through, inside, arriving, length, room)
            newest = _Queue(present, finished, full, dropped, failed)
            extra, ahead = self._work_off(p, met, kept, move, hold, newest)
        self.waiting[p] = (1.0, _LONGEST_MS, 0.0)
        if not over:
            usually, held, _ = inside.at(_usual(demanded))
            outside = max(0.0, present - within)
            random = min(outside, max(0.0, usually - held))
            if wobble is not None:
                random = outside * wobble
            each_ms = 1000 / finished if finished > 0 else 0.0
            if behind or cpu is None:
                uneven = self._door_spread(here, flow, cpu, full / together, spread)
            else:
                uneven = self._place_spread(here, flow, inside.rates, waiting_ms, cpu_ms, spread)
            burst = (self._let_go(here, flow, places, waiting_ms, parts) - 1) / 2
            uneven = max(uneven, min(uneven, (self.arrival_scv + 1) / 2) + burst)
            uneven = (at_once - 1 + 2 * uneven) / (at_once + 1)
            if batch > 1 and usually > held:
                # How even the work is changes the line, not that a batch is done in turn.
                alone, there, _ = singly.at(_usual(demanded))
                part = min((alone - there) / (usually - held), 1.0)
                uneven = part * uneven + 1 - part
            waits = random * uneven * each_ms
            self.door_scv[p] = inside.wait_scv(used)
            if batch > 1 and pool.group.batch_together:
                sure = 0.0 if wobble is None else 1 - wobble
                rest = inside.rest_of_batch(_usual(demanded), sure, outside)
                waits += rest.mean * 1000
                self.door_scv[p] = rest.scv
            self.waiting[p] = (
                taken if taken > 1e-9 else 0.0,
                waits / taken if taken > 1e-9 else 0.0,
                (outside - random) * each_ms + ahead,
            )
        if cpu is not None:
            station, busy = self.model.stations[cpu], self.busy[cpu]
            each = max(cpu_ms, 1e-9)
            queued, found = 0.0, None
            if finished > 0:
                needed = waiting_ms + cpu_ms + sum(own for own, _ in behind.values())
                # The queue at the CPU is that of exponential work, scaled by the spread; it
                # can't hold more than the requests let in.
                _, here_now, _ = plain.at(finished / plain.full_rate)
                queued = max(here_now / finished * 1000 - needed, 0.0) * (
                    spread if in_order else 1.0
                )
                queued = min(queued, max(places / finished * 1000 - needed, 0.0))
                station = self.model.stations[cpu]
                if station.order in ("sliced", "looped"):
                    found = _standstill(
                        station.order, speed / together / 1000, cpu_ms / 1000,
                        2 * spread - self.arrival_scv,
                        min((finished * cpu_ms + rest_ms) / speed, 0.99),
                    )  # fmt: skip
            own_wait = self._share_wait(cpu, cpu_ms, behind, queued, here, places * count)
            if found is not None:  # what waits at the services behind is no part of it
                own_wait = min(own_wait, found.delay * 1000)
            at_cpu = cpu_ms + own_wait
            busy.stretch = max(0.0, at_cpu / each - 1) if finished > 0 else 0.0
            busy.use = min(1.0, (finished * cpu_ms + rest_ms) / speed) if speed > 0 else 1.0
            busy.chance = 0.0
            if busy.stretch > 1e-9:
                # Who waits does so for a time that fits how full the CPU is, however short the
                # queue inside is.
                fits = busy.stretch * station.servers * (1 - busy.use)
                fits /= spread if in_order else 1.0
                busy.chance = max(erlang_c(station.servers, busy.use), min(fits, 1.0), 1e-6)
                busy.wait_ms = busy.stretch * each / busy.chance
            work = 2 * spread - self.arrival_scv
            busy.wait_scv = wait_scv(busy.use, work)
            busy.residual_ms = each * (1 + work) / 2
            busy.pauses = None
            if found is not None and busy.stretch > 1e-9:
                limit = speed / together / 1000
                busy.pauses = _pauses(found, limit, each, work, busy.use, busy.stretch * each)
            self.use[cpu] = (arriving * cpu_ms + rest_ms) / (self.capacity[cpu] * together)
            self.lost[cpu] = dropped
            self.used[cpu] = (finished * count + extra) * cpu_ms + rest_ms * count
            self.ahead[p] = extra * cpu_ms
            self.level[cpu] = present / together
            if length is not None:
                machines = count * together
                self._spend(cpu, station, machines, self.used[cpu] / machines, lasting, length)
        if length is not None:
            passed = finished / arriving if arriving > 0 else 1.0
            passed += extra / total if total > 0 else 0.0
        else:
            passed = 1 / demanded if over else 1.0
        for i in here:
            flow[i] *= passed
        return over

    def _handed(
        self, hand: Hand, networks: tuple[Workers, Workers], arriving: float
    ) -> tuple[Workers, Workers]:
        """Let the queues inside and before the places be those of a balancer's instances."""
        if hand.looks:
            first, second = (replace(each, hand=hand) for each in networks)
            return first, second
        use = min(arriving / networks[0].full_rate, 0.999)
        gaps = _in_turn(self.arrival_scv, hand, use)
        servers = max(1, round(networks[0].full_rate / networks[0].rates[0]))
        even = regular(gaps, 1.0, servers, use, shared=False)
        even = even._replace(waiting=even.waiting * (gaps + 1) / 2)
        first, second = (replace(each, even=even) for each in networks)
        return first, second

    def _place_spread(
        self,
        here: Sequence[int],
        flow: Sequence[float],
        rates: Sequence[float],
        away_ms: float,
        cpu_ms: float,
        spread: float,
    ) -> float:
        """Return how the spread of what holds a place scales the wait for one, with a CPU alone.

        How many requests end in a time varies with the average of the work and of the waiting that
        the requests of that time happen to have. The rate of a closed network depends on nothing
        but such averages. It changes with each by how many more requests are there with one more
        place (from the normalising constant of a product-form network; Buzen, 1973), and with the
        waiting for others that is this time multiplied by the rate a place adds.

        Args:
            here: The actions of the pool.
            flow: Requests a second of every action.
            rates: Requests finished with 1, 2, ... requests inside.
            away_ms: What a request waits for beside the CPU.
            cpu_ms: Its CPU time.
            spread: The average of the squared variations of the arrivals and of the CPU time.
        """
        total = sum(flow[i] for i in here)
        if total <= 0 or cpu_ms <= 0:
            return spread
        work = max(2 * spread - self.arrival_scv, 0.0)
        mean = sum(flow[i] * self.at_rest[i] for i in here) / total
        square = sum(flow[i] * (self.rest_variance[i] + self.at_rest[i] ** 2) for i in here) / total
        waited = max(square - mean * mean - work * cpu_ms * cpu_ms, 0.0)
        waited = waited / (away_ms * away_ms) if away_ms > 0 else 0.0
        adds = rates[-1] - (rates[-2] if len(rates) > 1 else 0.0)
        away = min(max(away_ms / 1000 * adds, 0.0), 1.0)
        ends = (1 - away) ** 2 * work + away**2 * waited
        return (self.arrival_scv + ends) / 2

    def _door_spread(
        self,
        here: Sequence[int],
        flow: Sequence[float],
        cpu: int | None,
        full: float,
        spread: float,
    ) -> float:
        """Return how the spread of what holds a place scales the wait for one.

        With the CPU full, places come free as fast as it finishes work. With every place taken
        and the CPU idle at times, they come free as the whole requests end, which vary less.
        """
        total = sum(flow[i] for i in here)
        if total <= 0 or cpu is None:
            return spread
        mean = sum(flow[i] * self.at_rest[i] for i in here) / total
        square = sum(flow[i] * (self.rest_variance[i] + self.at_rest[i] ** 2) for i in here) / total
        held = square / (mean * mean) - 1
        need = sum(flow[i] * self.work_of(cpu, i) for i in here) / total
        filled = min(full * need / self.capacity[cpu], 1.0) ** 2
        return filled * spread + (1 - filled) * (self.arrival_scv + held) / 2

    def _let_go(
        self,
        here: Sequence[int],
        flow: Sequence[float],
        places: int,
        waiting_ms: float,
        parts: Sequence[_Place],
    ) -> float:
        """Return how unevenly the places behind a full limit come free (:func:`bursts`).

        Some requests need the service that is slowest, others don't: they hit a cache, or are of
        another action. When all places are held for that service, nobody else gets in.

        Args:
            here: The actions of the pool.
            flow: Requests a second of every action.
            places: Requests an instance takes at once.
            waiting_ms: What a request waits for beside the queues.
            parts: The queues that its requests meet.
        """
        total = sum(flow[i] for i in here)
        slow = max(
            (part for part in parts if part.owner >= 0),
            key=lambda part: part.server[1] / part.server[0] / (1 - part.load),
            default=None,
        )
        if total <= 0 or slow is None:
            return 1.0
        chances = {
            s: sum(flow[i] * self._meets(s, i) for i in here) / total
            for s in {part.owner for part in parts if part.owner >= 0}
        }
        chance = chances[slow.owner]
        if chance >= ALWAYS or chance <= 0:
            return 1.0
        # What only those requests do that need the slow service, and what all do.
        only = {s for s, met in chances.items() if met <= chance * _SAME_BRANCH}
        meanwhile = 0.0
        for i in here:
            met = self._meets(slow.owner, i)
            for leg in self.actions[i].legs:
                if leg.in_path or leg.is_cpu or leg.station in only or leg.connections in only:
                    continue
                if met > 0 and leg.share <= met * _SAME_BRANCH:
                    slower = self.slower[leg.pool] if leg.pool >= 0 else 1.0
                    meanwhile += flow[i] / total * leg.share * leg.base_ms * slower
        meanwhile = min(meanwhile, waiting_ms)
        inner = [part for part in parts if part.owner in only]
        outer = [part for part in parts if part.owner not in only]
        front = Workers.of(
            places,
            [part.server for part in outer],
            (waiting_ms - meanwhile) / 1000,
            1.0,
            [part.others for part in outer],
            [part.load for part in outer],
        )
        part = Workers.of(
            places,
            [(n, time / chance) for n, time in (p.server for p in inner)],
            meanwhile / chance / 1000,
            1.0,
            [part.others for part in inner],
            [part.load for part in inner],
        )
        return bursts(front.rates, part.rates, chance)

    def _worker_spread(self, cpu: int | None, flow: Sequence[float]) -> tuple[float, bool]:
        """Return how the spread of arrivals and work scales the waits, and the CPU's order.

        The closed network assumes exponential times; steadier work waits less.
        """
        if cpu is None:
            return (self.arrival_scv + 1) / 2, False
        station = self.model.stations[cpu]
        _, _, spread = station.mixed(flow)
        return (self.arrival_scv + spread) / 2, station.order in ("in_order", "looped")

    def _behind(
        self,
        p: int,
        here: Sequence[int],
        flow: Sequence[float],
        total: float,
        cpu: int | None,
        length: float | None,
        connections: int | None = None,
    ) -> dict[int, tuple[float, float]]:
        """Return the queues behind a pool that its own workers can fill.

        With 4 workers a database never sees more than 4 requests from them, so its queue is
        part of the same closed network. The load of other callers takes their share of it.
        With ``connections`` only what a request does while it holds one of them counts.

        Returns:
            By station: the average time a request needs there in milliseconds, at the speed that
            an event or missing CPU credits leave it, and the share of the station that other
            callers need.
        """
        if total <= 0:
            return {}
        found: dict[int, float] = {}
        # Whoever waits for another action waits for the services that one uses.
        runs = [(i, i, 1.0) for i in here]
        if connections is None:
            runs += [(i, j, n) for i in here for j, n in self.within[i].items()]
        for i, j, times in runs:
            for leg in self.actions[j].legs:
                s = leg.station
                if leg.in_path or s < 0 or s == cpu:
                    continue
                if connections is not None and leg.connections != connections:
                    continue
                station = self.model.stations[s]
                if station.pool == p or station.kind != "queue" or self.use[s] < 0.05:
                    continue
                own = times * self.work_of(s, j) / station.capacity * station.servers * 1000
                found[s] = found.get(s, 0.0) + flow[i] / total * own
        ours = self._with_awaited(here) if connections is None else here
        out: dict[int, tuple[float, float]] = {}
        for s, own in found.items():
            station = self.model.stations[s]
            speed, _ = self._speed(s, station, length)
            slowed = self.slowed[s] = self.capacity[s] / speed if speed > 0 else 1.0
            count = self.ready[station.pool] if station.per_instance else 1.0
            rest = sum(flow[a] * units for a, units in station.work.items() if a not in ours)
            if self.beside:  # what the other instances of a group that is divided need
                rest += sum(self.beside[a] * n for a, n in station.work.items() if a in ours)
            # What the actions of other groups need; the other instances are in the network.
            out[s] = (own * slowed, min(rest * slowed / (station.capacity * count), 0.98))
        return out

    def _narrowest(
        self,
        p: int,
        here: Sequence[int],
        flow: Sequence[float],
        total: float,
        behind: dict[int, tuple[float, float]],
    ) -> float:
        """Let a connection pool stand for the services behind it where it is the tighter one.

        With workers before it, a connection pool is one more queue inside the closed network:
        never longer than the workers there are. Its connections are held for the whole query,
        so either they run out first or the database does, and only that one makes a queue.

        Returns:
            Time spent in the queues of the services it stands for, in milliseconds.
        """
        moved = 0.0
        if total <= 0:
            return moved
        for index in self.model.pools[p].stations:
            pool = self.model.stations[index]
            if pool.dimension != _CONNECTIONS:
                continue
            held = queued = slower = 0.0
            for i in here:
                for leg in self.actions[i].legs:
                    if leg.connections != index:
                        continue
                    share = flow[i] / total * leg.share
                    held += share * leg.base_ms * (self.slower[leg.pool] if leg.pool >= 0 else 1.0)
                    if leg.station >= 0:
                        later = self._later_ms(leg.station, i)
                        wait = self.busy[leg.station].mean_ms
                        if self.model.stations[leg.station].order != "shared":
                            wait = max(wait - later, 0.0)
                        slower += share * leg.visits * later
                        queued += share * leg.visits * min(wait, self.patience_s * 1000)
            # The services the pool leads to; what they do per second with nothing before them.
            led = [s for s in behind if self.model.stations[s].pool == pool.towards]
            if held <= 0:
                continue
            held += slower
            if led:
                busiest = max(
                    behind[s][0] / (1 - behind[s][1]) / self._servers(self.model.stations[s])
                    for s in led
                )
                # Every instance has connections of its own to a service they share. With as many
                # connections as servers the queue is at the connections.
                if busiest > 1.01 * held / (pool.servers * self.ready[p]):
                    continue
                queued = min(queued, self._let_in(index, here, led, behind, held, total))
                moved += slower + queued
            for s in led:
                del behind[s]
            behind[index] = (held + queued, 0.0)
        return moved

    def _servers(self, station: Station) -> int:
        """Return the servers of all copies of a station."""
        return max(
            1, round(station.servers * (self.ready[station.pool] if station.per_instance else 1))
        )

    def _let_in(
        self,
        index: int,
        here: Sequence[int],
        led: Sequence[int],
        behind: dict[int, tuple[float, float]],
        held: float,
        arriving: float,
    ) -> float:
        """Return the time in the queues of services that only a few connections lead to.

        There are never more requests at them than connections: with 3 of them nothing waits
        for a database with 4 CPUs.
        """
        stations = [(self._servers(self.model.stations[s]), behind[s][0] / 1000) for s in led]
        elsewhere = max(held - sum(behind[s][0] for s in led), 0.0)
        pool = self.model.stations[index]
        customers = max(1, round(pool.servers * self.ready[pool.pool]))
        inside = Workers.of(
            customers, stations, elsewhere / 1000, loads=[behind[s][1] for s in led]
        )
        rate = min(arriving, inside.full_rate * 0.999)
        _, within, _ = inside.at(rate / inside.full_rate)
        queued = max(within / rate * 1000 - elsewhere - sum(behind[s][0] for s in led), 0.0)
        needs = sum(
            own * erlang_c(n, min(self.use[s], 0.99)) / n
            for (n, own), s in zip(stations, led, strict=True)
        )
        for (n, own), s in zip(stations, led, strict=True):
            station = self.model.stations[s]
            if needs <= 0 or any(a not in here for a in station.work):
                continue
            visits = self._visits_each(s)
            share = own * erlang_c(n, min(self.use[s], 0.99)) / n / needs
            wait = queued * share / visits
            count = self.ready[station.pool] if station.per_instance else 1.0
            usual = own / self.slowed[s] * 1000 / visits
            self.bounded[s] = (wait, wait / max(usual, 1e-9), customers / count,
                               None)  # fmt: skip
        return queued

    def _pool_inside(self, index: int, station: Station, flow: Sequence[float]) -> None:
        """Say how full a connection pool behind workers is; its queue is found with theirs."""
        busy, count = self.busy[index], self.ready[station.pool]
        visits, mean, _ = self._hold_work(index, flow)
        self.lost[index] = busy.wait_ms = busy.backlog_ms = busy.stretch = 0.0
        needed = visits * mean / (self.capacity[index] * count) if count else 0.0
        used = min(needed, 1.0)
        self.used[index] = used * self.capacity[index] * count
        self.use[index] = used * self.pressed.get(index, 1.0)
        busy.use, busy.chance, self.level[index] = used, 0.0, used * station.servers
        if index in self.bounded and visits > 0:
            wait_ms, busy.stretch, *_ = self.bounded[index]
            busy.chance = max(erlang_c(station.servers, min(used, 0.999)), 1e-12)
            busy.wait_ms = wait_ms / busy.chance
            self.level[index] += visits / count * wait_ms / 1000

    def _visits_each(self, index: int) -> float:
        """Return how often a request that uses a station does so, on average."""
        users = self.model.stations[index].work
        if not users:
            return 1.0
        each = sum(self._visits(index, a) * self.runs.get(a, 1.0) for a in users)
        return max(each / len(users), 1e-9)

    def _share_wait(
        self,
        cpu: int | None,
        cpu_ms: float,
        behind: dict[int, tuple[float, float]],
        queued: float,
        here: Sequence[int],
        customers: float,
        settling: float | None = None,
    ) -> float:
        """Divide the queueing inside a pool between the CPU and what is behind it.

        Args:
            cpu: The CPU of the pool; None for a connection pool.
            cpu_ms: What a request needs there.
            behind: The services behind it.
            queued: The queueing of a request in all.
            here: The actions that use the pool.
            customers: Most requests the pool lets through at once.
            settling: How much of the queue is chance while it grows or shrinks.

        Returns:
            The part at the CPU.
        """
        if not behind:
            return queued
        guesses: dict[int, float] = {}
        if cpu is not None:
            servers = self.model.stations[cpu].servers
            busy = min(self.use[cpu], 0.99)
            guesses[cpu] = cpu_ms * erlang_c(servers, busy) / (servers * (1 - busy))
        for s, (own, _) in behind.items():
            station = self.model.stations[s]
            used = min(self.use[s], 0.99)
            guesses[s] = own * erlang_c(station.servers, used) / (station.servers * (1 - used))
        total = sum(guesses.values())
        if total <= 0:
            return queued
        ours = self._with_awaited(here)
        for s, (own, _) in behind.items():
            station = self.model.stations[s]
            if all(a in ours for a in station.work):
                visits = self._visits_each(s)
                if cpu is None:  # only those that need a connection are counted
                    visits /= max(max(self._meets(s, a) for a in station.work), 1e-9)
                wait = queued * guesses[s] / total / visits
                count = self.ready[station.pool] if station.per_instance else 1.0
                usual = own / self.slowed[s] / visits
                self.bounded[s] = (wait, wait / max(usual, 1e-9), customers / count,
                                   settling)  # fmt: skip
        return queued * guesses[cpu] / total if cpu is not None else 0.0

    def _away(self, i: int, cpu: int | None) -> float:
        """Return how long a request holds its worker without using the CPU."""
        action, out = self.actions[i], 0.0
        for leg in action.legs:
            if leg.in_path or (leg.is_cpu and leg.station == cpu):
                continue
            base = leg.base_ms * (self.slower[leg.pool] if leg.pool >= 0 else 1.0)
            if leg.awaits >= 0:
                base += leg.visits * self._beyond(leg.awaits, action.handler)
            if leg.station >= 0 and not self._closed(leg.station, action.handler):
                waited = self._waited_ms(leg.station, i)
                base += leg.visits * min(waited, self.patience_s * 1000)
            out += leg.share * base
        return min(out, self.patience_s * 1000)

    def _waited_ms(self, s: int, action: int) -> float:
        """Return what a visit of an action to a station takes beyond its usual own time."""
        waited = self.busy[s].mean_ms
        if self.model.stations[s].order == "shared":  # elsewhere it is in the backlog
            waited += self._later_ms(s, action)
        return waited

    def _later_ms(self, s: int, action: int) -> float:
        """Return how much longer a visit of an action takes where the work itself is slower."""
        if self.slowed[s] == 1:
            return 0.0
        station = self.model.stations[s]
        visits = max(station.visits.get(action, 1.0), 1e-9)
        own = self.work_of(s, action) / visits / station.capacity * station.servers * 1000
        return self._longer_ms(s, own)

    def _longer_ms(self, s: int, own_ms: float) -> float:
        """Return what an event or missing CPU credits add to work of ``own_ms``."""
        return (self.slowed[s] - 1) * own_ms

    def _closed(self, s: int, handler: int) -> bool:
        """Whether a station's queue is counted by :meth:`_behind`."""
        station = self.model.stations[s]
        if station.pool == handler:
            return station.dimension == _CONNECTIONS
        return station.kind == "queue" and self.use[s] >= 0.05

    def _functions(
        self, p: int, pool: Pool, flow: list[float], kept: list[float], length: float | None
    ) -> None:
        """Start as many runs at once as the requests need, up to the limits."""
        elastic = pool.group.elastic
        if elastic is None:
            return
        pace = elastic.queue or usual_pace()
        here = [i for i, a in enumerate(self.actions) if a.handler == p]
        users = here or sorted({a for s in pool.stations for a in self.model.stations[s].work})
        need = sum(flow[i] * self.inside[i] / 1000 for i in users if i in here)
        need += sum(flow[i] * self.at_rest[i] / 1000 for i in users if i not in here)
        high = max(elastic.high * self.factor[p], 1e-9)
        prepared = min(self.kept[p], high)  # whether requests come or not
        before = max(self.ready[p], prepared)
        room, late = high, 0.0
        if length is not None and elastic.grow is not None:
            if pool.backlog_only and any(self.actions[i].queues for i in here):
                high = min(high, pace.most)
                begin, more = min(max(before, pace.start), high), length * pace.per_min / 60
                room = min(high, begin + more)
                # They come evenly, so for a part of the step there are fewer than at its end.
                short = max(min(need, room) - begin, 0.0)
                late = short * short / more / 2
            else:
                room = min(
                    high, before + max(elastic.grow * length, value_of("lambda.scale_per_10s"))
                )
        # Runs come and go at random, so some requests meet a full limit well before the average
        # reaches it (Erlang's loss formula). Work from a queue waits for its turn instead.
        share = 1.0 if need <= room - late or need <= 0 else (min(need, room) - late) / need
        if not pool.backlog_only and need > high - 4 * math.sqrt(high):
            share = min(share, 1 - _refused(high, need))
        requests = sum(flow[i] for i in users)
        new = max(0.0, min(need, room) - before)
        over = self.beyond_kept[p] = _beyond(prepared, need, requests)
        cold = steady = value_of("lambda.cold_share") * over
        if length is not None and requests > 0:
            cold = min(1.0, steady + new / (requests * length))
        self.cold[p] = (cold, pool.group.cold_start_ms)
        self.worker_use[p] = need / high
        self.occupied[p] = min(need, room) / high
        self.ready[p] = max(min(need, room), 1e-9)
        self.crowd[p] = 0.0 if share >= 1 else 1 - share
        self.waiting[p] = (0.0, 0.0, 0.0)
        if pool.backlog_only and pool.group.batch > 1 and requests > 0 and need < high:
            self._wait_for_run(p, pool.group.batch, round(high), need / high, need / requests)
        if share < 1:
            for i in users:
                flow[i] *= share
                if not pool.backlog_only:
                    kept[i] *= share

    def _wait_for_run(self, p: int, batch: int, runs: int, use: float, seconds: float) -> None:
        """Let messages wait for one of the runs a function may have, and for their batch.

        Args:
            p: The function's pool.
            batch: Most messages a run takes, to finish them together.
            runs: Most runs at once.
            use: Share of them the messages need.
            seconds: What one message takes.
        """
        if not 1 <= runs <= _ONE_LINE or use < _FEW_RUNS:
            return
        inside = replace(Workers.of(runs, [], seconds), batch=batch)
        present, held, taken = inside.at(use)
        if taken <= 1e-9:
            return
        rest = inside.rest_of_batch(use)
        wait = (present - held) / (use * inside.full_rate) + rest.mean
        self.waiting[p], self.door_scv[p] = (taken, wait * 1000 / taken, 0.0), rest.scv


def _standstill(
    order: Order, limit: float, work: float, spread: float, use: float
) -> Standstill | Looped:
    """Return how a container with a CPU limit stands still, with the kernel's usual period."""
    period = value_of("container.cpu_period_ms") / 1000
    if order == "looped":
        return looped(limit, work, spread, use, period)
    return standstill(limit, work, spread, use, period, value_of("container.machine_vcpus"))


def _pauses(
    found: Standstill | Looped, limit: float, work_ms: float, spread: float, use: float,
    delay_ms: float,
) -> Pauses | Turns:  # fmt: skip
    """Return what requests of any size meet there when an average one is held up this long."""
    if isinstance(found, Looped):
        return Turns.of(found, limit, work_ms, spread, use, delay_ms)
    return Pauses.of(found, limit, work_ms, spread, use, delay_ms)


def _held_up(
    found: Standstill | Looped, limit: float, work: float, spread: float, use: float,
    against: Compared | Regular | None,
) -> float:  # fmt: skip
    """Return how long requests are held up there, for the way a balancer hands them out."""
    if against is None:
        return found.delay
    period = value_of("container.cpu_period_ms") / 1000
    # A loop has a queue also without the limit, which is shorter by as much as any.
    free = found.free if isinstance(found, Looped) else 0.0
    return free * against.waiting + shorter(
        limit, work, spread, use, period, found.delay - free, against.waiting, against.chance
    )


def _sliced_level(
    order: Order, limit: float, work: float, spread: float,
    handed: Callable[[float], Compared | Regular] | None, use: float,
) -> float:  # fmt: skip
    """Return the average number of requests in a container with a CPU limit.

    ``handed`` compares its queue at some use with that of requests handed out at random.
    """
    use = min(use, 0.999)
    if use >= 0.999:  # the formula stops short of a full limit; the queue grows as any other
        return math.inf
    found = _standstill(order, limit, work, spread, use)
    delay = _held_up(found, limit, work, spread, use, handed(use) if handed else None)
    return use * limit * (1 + delay / work)


def _settles(use: float, finished: float, spread: float = 1.0) -> bool:
    """Return whether a queue forgets how long it was within a step.

    Args:
        use: Share of its servers in use.
        finished: Requests it finishes in that time when they are all busy.
        spread: ``(Ca² + Cs²) / 2``.
    """
    slack = 1 - use
    return finished * slack * slack >= spread


def _level_in_line(servers: int, mix: Mix, spread: float, beside: int, use: float) -> float:
    """Return the average number of requests in a system that serves unlike work in order.

    ``beside`` servers are left to the others when one has a heavy request.
    """
    busy = servers * min(use, 1.0)
    waiting = in_system(servers, use, spread) - busy
    return busy + waiting * longer(beside, mix, use)


def _level_handed(
    level: Callable[[float], float],
    servers: float,
    rates: tuple[float, ...],
    hand: Hand,
    use: float,
) -> float:
    """Return the requests at one of the instances that a balancer looks at."""
    busy = servers * min(use, 1.0)
    return busy + (level(use) - busy) * compared(rates, hand, use).waiting


def _evenly(
    gaps: float, spread: float, servers: int, shared: bool, sliced: bool, use: float
) -> Regular:
    """Compare the queue of an instance that gets its requests in turn with one at random."""
    found = regular(gaps, spread, servers, use, shared=shared)
    if sliced:  # its formula takes arrivals at random
        return found._replace(waiting=found.waiting * (gaps + spread) / (1 + spread))
    return found


def _level_in_turn(
    level: Callable[[float], float],
    servers: float,
    even: Callable[[float], Regular],
    now: Regular,
    use: float,
) -> float:
    """Return the requests at one of the instances that get them in turn.

    ``now`` is how it compares at the load there is, which a settled queue has.
    """
    busy = servers * min(use, 1.0)
    waiting = level(use) - busy
    if use < _QUIET:
        return busy + waiting * now.waiting
    # A queue that has grown is as long as one at a higher use, whose gaps matter less.
    return busy + waiting * max(now.waiting, even(use).waiting)


def _turning(even: Callable[[float], Regular], now: Regular, use: float) -> Regular:
    """Return the same comparison for containers with a CPU limit."""
    if use < _QUIET:
        return now
    grown = even(use)
    return Regular(max(now.waiting, grown.waiting), max(now.chance, grown.chance))


def _in_turn(gaps: float, hand: Hand, use: float) -> float:
    """Return how uneven the gaps at one instance are when each gets its turn."""
    kept = turned(hand.balancers, use) * hand.picked**2
    return kept * gaps / max(hand.turns or hand.instances, 1.0) + 1 - kept


def _moved(
    level: Callable[[float], float],
    arriving: float,
    full: float,
    length: float,
    room: float,
    present: float,
    wobbled: float,
) -> Moved:
    """Move the queue of one older instance over a step."""
    return settle(level, present, arriving, full, length, room, wobbled)


def _wait_longer(busy: Busy, more_ms: float, each: float) -> Busy:
    """Let everybody wait for more requests first, of which ``each`` are done in a millisecond."""
    busy.backlog_ms += more_ms
    busy.stretch += more_ms * each
    busy.certain += more_ms * each
    return busy


def _alike(queues: Sequence[Left], apart: float) -> list[Left]:
    """Take instances whose queues have about the same length as one, so few are followed.

    Args:
        queues: The instances.
        apart: Queues that differ by no more are the same.
    """
    out: list[Left] = []
    first = 0.0
    for one in sorted(queues, key=attrgetter("present")):
        if out and one.present - first <= apart:
            last = out[-1]
            both = last.instances + one.instances
            out[-1] = Left(both, *(
                (last.instances * a + one.instances * b) / both
                for a, b in ((last.present, one.present), (last.wobble, one.wobble))
            ))  # fmt: skip
        else:
            out.append(one)
            first = one.present
    return out


def _let_through(
    inside: Workers, arriving: float, length: float, room: float, present: float, wobbled: float
) -> Moved:
    """Move the requests in and before one older instance with limited workers over a step."""
    level = partial(_present, inside)
    return _moved(level, arriving, inside.full_rate, length, room, present, wobbled)


def _present(inside: Workers, use: float) -> float:
    """Return the requests in and before an instance with limited workers at a use."""
    return inside.at(use)[0]


def _level_at_once(crowd: Workers, spread: float, use: float) -> float:
    """Return the average number of requests in a system to which several come at once."""
    present, inside, _ = crowd.at(use)
    return inside + (present - inside) * spread


def _beyond(kept: float, need: float, requests: float) -> float:
    """Return the share of a function's requests that its prepared environments don't take.

    A request goes to one of them when one is free, so those that find all of them taken are the
    refused ones of Erlang's loss formula. Each takes ten requests a second at the most.
    """
    if kept < 1:
        return 1.0
    if need <= 0 or requests <= 0:
        return 0.0
    most = kept * value_of("lambda.rps_per_concurrency")
    return max(_refused(kept, need), 1 - most / requests, 0.0)


def _refused(room: float, need: float) -> float:
    """Return the share of random requests that find ``room`` places taken."""
    return _loss(max(1, round(room)), round(min(need / room, 100.0) * 500))


@lru_cache(maxsize=4096)
def _loss(places: int, step: int) -> float:
    use = step / 500
    if places > 20_000 or use > 20:
        return max(0.0, 1 - 1 / use)
    return erlang_b(places, use * places)


def _together(pool: Pool, count: float) -> int:
    """Return how many instances work on one line of requests."""
    whole = max(1, round(count))
    return whole if pool.backlog_only and whole * int(pool.workers or 1) <= _ONE_LINE else 1


def _room(pool: Pool, servers: int) -> float:
    """Return the most requests one instance holds, in service and waiting."""
    if pool.queue_limit is None or pool.backlog_only:
        return math.inf
    return pool.queue_limit + servers


def _usual(demanded: float) -> float:
    """Return the utilisation whose queue is chance and not backlog.

    A queue at 95% comes and goes; what stands beyond it was left by an overload.
    """
    return min(demanded, 0.95)


def _seconds(station: Station) -> float:
    """Return how many seconds of its sustained rate a quota's bucket holds."""
    if station.burst is None or station.burst.baseline <= 0:
        return 0.0
    return station.burst.credits / station.burst.baseline
