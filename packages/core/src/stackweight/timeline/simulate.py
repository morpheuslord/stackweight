"""Step a model through a load profile.

Each step takes the profile's multiplier, adds the retries of the last step's failures, moves
every queue, credit balance and quota (:class:`~stackweight.timeline.system.System`), then lets
the autoscalers look at the metrics. The state at the start is that of a system that has been
running: a repeating profile is run through once before anything is recorded, and any other
first runs for some hours at its opening level.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import accumulate
from typing import Final

from stackweight.timeline.ahead import look_ahead
from stackweight.timeline.apart import Part
from stackweight.timeline.distribution import (
    gamma_quantiles,
    gamma_share,
    mixed_quantiles,
    percentiles,
    time_quantiles,
)
from stackweight.timeline.facts import value_of
from stackweight.timeline.hits import halves_of
from stackweight.timeline.leaving import Leaving, blind, longer_than
from stackweight.timeline.model import LoadModel, Pool
from stackweight.timeline.nodes import ClusterNodes, Share
from stackweight.timeline.profiles import Curve
from stackweight.timeline.refill import Refill
from stackweight.timeline.respond import distribution, moments
from stackweight.timeline.retrying import Retries
from stackweight.timeline.scaler import Change, Hosts, Room, Scaler
from stackweight.timeline.schema import ColdCacheDef
from stackweight.timeline.spreading import Spreading
from stackweight.timeline.system import Outcome, System

__all__ = ["Happening", "Run", "Series", "simulate"]

_LEVELS: Final = (0.5, 0.95, 0.99)
_SETTLE_S: Final = 3 * 3600.0
_SETTLE_STEPS: Final = 600
_FINER: Final = 0.1
"""While a cache fills, a step is at most this part of how far it has filled."""
_FINEST: Final = 40
"""The most parts one step is split into for that."""


@dataclass(frozen=True, slots=True)
class Happening:
    """An event of the profile, with its target as pool positions.

    With ``zone`` the instances that are gone are those of that zone.
    """

    pools: tuple[int, ...]
    start: float
    end: float
    capacity: float
    slower: float
    zone: str = ""


@dataclass(slots=True)
class Series:
    """Figures per step.

    Attributes:
        offered: Events per second that clients and jobs start, by action.
        attempts: The same with retries.
        served: Events per second finished, by action.
        errors: Share of the events that failed after every retry, by action.
        mean: Average response time in milliseconds, by action.
        p50: Half are faster.
        p95: 95% are faster.
        p99: 99% are faster.
        ready: Instances that serve, by pool.
        paid: Instances paid for, by pool.
        hosts: Machines paid for behind a pool's containers.
        use: Utilisation, by station.
        lost: Share of the work refused or given up, by station.
        credits: Share of the credits left, by station.
        surplus: Units used beyond the credits, by station, in all.
        capacity: Capacity, by station, for tables that scale.
        age: Seconds the oldest message waits, by pool that works from a queue.
        waiting: Events waiting, by the same pools.
        worker_use: Share of the workers or of the runs at once that the load needs, by pool.
        occupied: Share of them that is taken, by the same pools.
        cold: Share of requests that start a new environment, by pool.
        wobble: How much of the queue at each station is chance.
        door_wobble: The same of the queue for a place, by pool.
        uneven: The load of the busiest instance over that of an average one, by pool where some
            instances get more than others.
        why: Why they do at the worst moment: ``zone``, ``new``, ``weights`` or ``clients``.
        blind: Share of the requests that go to instances which are gone, by pool where a balancer
            has to notice that.
        beside: By action, for each of its parts that shares a CPU: the share of the answered
            requests that had it, and how long it took them in milliseconds.
    """

    offered: list[list[float]]
    attempts: list[list[float]]
    served: list[list[float]]
    errors: list[list[float]]
    mean: list[list[float]]
    p50: list[list[float]]
    p95: list[list[float]]
    p99: list[list[float]]
    ready: list[list[float]]
    paid: list[list[float]]
    hosts: dict[int, list[float]]
    use: list[list[float]]
    lost: list[list[float]]
    credits: dict[int, list[float]]
    surplus: dict[int, list[float]]
    capacity: dict[int, list[float]]
    age: dict[int, list[float]]
    waiting: dict[int, list[float]]
    worker_use: dict[int, list[float]]
    occupied: dict[int, list[float]]
    cold: dict[int, list[float]]
    wobble: list[list[float]]
    door_wobble: list[list[float]]
    beside: dict[int, list[list[tuple[float, float]]]]
    uneven: dict[int, list[float]] = field(default_factory=dict)
    why: dict[int, str] = field(default_factory=dict)
    blind: dict[int, list[float]] = field(default_factory=dict)

    @property
    def by_action(self) -> list[tuple[list[float], ...]]:
        """The figures of each action, one list per figure."""
        figures = (
            *(self.offered, self.attempts, self.served, self.errors),
            *(self.mean, self.p50, self.p95, self.p99),
        )
        return list(zip(*figures, strict=True))

    @staticmethod
    def of(model: LoadModel) -> Series:
        """Return empty series for a model."""
        actions, pools = range(len(model.actions)), range(len(model.pools))
        stations = range(len(model.stations))

        def per(items: Sequence[int]) -> list[list[float]]:
            return [[] for _ in items]

        elastic = {p for p in pools if model.pools[p].group.elastic is not None}
        limited = {p for p in pools if model.pools[p].workers is not None}
        nodes = {n.first + i for n in model.nodes for i in range(n.count)}
        burst = [s for s in stations if model.stations[s].burst is not None]
        handed = [p for p in pools if model.pools[p].group.dispatch is not None]
        return Series(
            offered=per(actions),
            attempts=per(actions),
            served=per(actions),
            errors=per(actions),
            mean=per(actions),
            p50=per(actions),
            p95=per(actions),
            p99=per(actions),
            ready=per(pools),
            paid=per(pools),
            hosts={p: [] for p in pools if model.pools[p].group.hosts is not None},
            use=per(stations),
            lost=per(stations),
            credits={s: [] for s in burst},
            surplus={s: [] for s in burst if model.stations[s].unlimited},
            capacity={s: [] for s in stations if _changes(model, s)},
            age={p: [] for p in pools if model.pools[p].backlog_only},
            waiting={p: [] for p in pools if model.pools[p].backlog_only},
            worker_use={p: [] for p in elastic | limited | nodes},
            occupied={p: [] for p in elastic | limited},
            cold={p: [] for p in elastic},
            wobble=per(stations),
            door_wobble=per(pools),
            beside={i: [[] for _ in legs] for i, legs in _side_by_side(model).items()},
            uneven={p: [] for p in handed},
            blind={p: [] for p in handed},
        )


def _side_by_side(model: LoadModel) -> dict[int, list[int]]:
    """Return the legs of each action whose work shares a CPU with that of the others.

    Those of a pool with limited workers are left out: its crowd stays outside.
    """
    out: dict[int, list[int]] = {}
    for i, action in enumerate(model.actions):
        if not action.external or action.handler < 0:
            continue
        if model.pools[action.handler].workers is None:
            legs = [
                n for n, leg in enumerate(action.legs)
                if leg.station >= 0 and model.stations[leg.station].order != "in_order"
                and model.stations[leg.station].kind == "queue"
            ]  # fmt: skip
            if legs:
                out[i] = legs
    return out


def _changes(model: LoadModel, station: int) -> bool:
    found = model.stations[station]
    return found.autoscale is not None or found.source == "on_demand"


@dataclass(slots=True)
class Run:
    """The outcome of a simulation.

    Attributes:
        step_s: Length of a step.
        times: The start of each step, in seconds.
        series: Figures per step.
        changes: Changes of the instance count, by pool.
        table_changes: Changes of a table's provisioned capacity, by station.
        first: Instances at the first recorded step, by pool.
    """

    step_s: float
    times: list[float]
    series: Series
    changes: dict[int, list[Change]]
    table_changes: dict[int, list[Change]]


@dataclass(slots=True)
class _OnDemand:
    """An on-demand table: it serves up to twice its last peak at once."""

    first: float
    quota: float
    recent: deque[tuple[float, float]] = field(default_factory=deque)
    peak: float = 0.0

    def capacity(self, now: float, used: float) -> float:
        self.recent.append((now, used))
        window = value_of("dynamodb.on_demand_window_s")
        while self.recent and self.recent[0][0] < now - window:
            self.peak = max(self.peak, self.recent.popleft()[1])
        return min(self.quota, max(self.first, self.peak * value_of("dynamodb.on_demand_growth")))


def _same(state: Sequence[float], before: Sequence[float]) -> bool:
    """Whether two states are equal to about ten digits."""
    if state == before:
        return True
    return all(a == b or abs(a - b) <= 1e-10 * abs(b) for a, b in zip(state, before, strict=True))


def _joined(parts: Sequence[tuple[float, Outcome]]) -> Outcome:
    """Return the outcome of a step from those of its parts and their shares of it."""

    def average(pick: Callable[[Outcome], list[float]]) -> list[float]:
        rows = zip(*(pick(o) for _, o in parts), strict=True)
        return [sum(w * x for (w, _), x in zip(parts, row, strict=True)) for row in rows]

    mean = average(lambda o: o.mean)
    square = average(lambda o: [v + m * m for v, m in zip(o.variance, o.mean, strict=True)])
    return Outcome(
        average(lambda o: o.served),
        average(lambda o: o.kept),
        mean,
        [max(s - m * m, 0.0) for s, m in zip(square, mean, strict=True)],
    )


class _Simulation:
    def __init__(
        self,
        model: LoadModel,
        curves: Sequence[Curve],
        happenings: Sequence[Happening],
        cold_cache: ColdCacheDef | None,
    ) -> None:
        self.model = model
        self.curves = curves
        self.happenings = happenings
        self.cold_cache = cold_cache
        self.refill: Refill | None = None
        self.system = System(model)
        self.at = 0.0
        self.scalers: dict[int, Scaler] = {}
        self.nodes = [ClusterNodes.of(n, model.pools) for n in model.nodes]
        self.node_pools = {
            n.model.first + i: (n, i) for n in self.nodes for i in range(n.model.count)
        }
        for p, pool in enumerate(model.pools):
            rule = pool.group.scaling
            hosts: Room | None = self._room(p, pool)
            if rule is not None and p not in self.node_pools:
                start = min(max(pool.instances, rule.min), rule.max)
                joins = pool.group.ready_after + _admitted(pool)
                self.scalers[p] = Scaler(rule, joins, start, hosts=hosts)
                self.system.ready[p] = start
        self.fleet = list(self.system.ready)
        self.spread = {
            p: Spreading(pool.group.dispatch, self.system.ready[p], model.rate_at(p))
            for p, pool in enumerate(model.pools)
            if pool.group.dispatch is not None and not pool.backlog_only
        }
        self.system.split_at_rest()
        self.load = [0.0] * len(model.pools)
        self.leaving = {
            p: Leaving(spread.dispatch.drain)
            for p, spread in self.spread.items()
            if p in self.scalers
        }
        self.left: dict[int, float] = {}
        self.tables: dict[int, Scaler] = {}
        self.on_demand: dict[int, _OnDemand] = {}
        for s, station in enumerate(model.stations):
            if station.autoscale is not None:
                rule = station.autoscale
                start = min(max(station.capacity, rule.min), rule.max)
                apply = value_of("dynamodb.scale_apply_s")
                self.tables[s] = Scaler(rule, apply, start, whole=False)
                self.system.capacity[s] = start
            elif station.source == "on_demand":
                quota = value_of("dynamodb.table_quota")
                self.on_demand[s] = _OnDemand(station.capacity, quota)
        self.elastic_paid = [p.instances for p in model.pools]
        self.kept_warm: dict[int, deque[tuple[float, float]]] = {}
        self.failing = [0.0] * len(model.actions)
        self.owed = [0.0] * len(model.actions)
        self.retries = model.clients.retries
        self.trying = Retries(len(model.actions), self.retries, model.clients.backoff)
        self.last: tuple[list[float], Outcome] | None = None
        self.recorded: list[tuple[tuple[float, ...], tuple[float, ...]] | None]
        self.recorded = [None] * len(model.actions)
        self.beside = _side_by_side(model)
        self.shapes: dict[tuple[int, int, int], list[float]] = {}

    def _room(self, p: int, pool: Pool) -> Room | None:
        """Return the machines a pool's instances need: its own, or a cluster's nodes."""
        if pool.group.hosts is not None:
            return Hosts.of(pool.group.hosts)
        for nodes in self.nodes:
            if p in nodes.model.workloads.values() and nodes.pods.keys() >= set(pool.members):
                share = Share(nodes, pool.members)
                share.ask(-math.inf, pool.instances)
                return share
        return None

    # One step ---------------------------------------------------------------------------------

    def advance(
        self, now: float, step: float, multipliers: Sequence[float], series: Series | None
    ) -> None:
        model, system = self.model, self.system
        self.at = now
        base = [a.rate * m for a, m in zip(model.actions, multipliers, strict=True)]
        attempts = [
            self.trying.attempts(i, rate, step) if model.actions[i].external else rate
            for i, rate in enumerate(base)
        ]
        self._starved(attempts)
        for scaler in self.scalers.values():
            scaler.arrive(now, step)
        self.left.clear()
        for p, scaler in self.scalers.items():
            if p in self.leaving and scaler.ready < self.fleet[p]:
                self.left[p] = self.fleet[p] - scaler.ready
                self.leaving[p].leave(now, self.left[p])
            self.fleet[p] = scaler.ready
        for p, (nodes, i) in self.node_pools.items():
            nodes.arrive(now + step / 2)
            system.ready[p] = float(nodes.ready[i])
            system.worker_use[p] = nodes.pressure(i)
        for s, scaler in self.tables.items():
            scaler.arrive(now, step)
            system.capacity[s] = scaler.ready
        self._prepare(now, attempts, step)
        offered = [a + o / step for a, o in zip(attempts, self.owed, strict=True)]
        end = now + step
        if self.refill is not None and self.cold_cache is not None:
            outcome = self._step_cold(
                self.refill, now - self.cold_cache.at, offered, attempts, step
            )
        else:
            outcome = self._step(offered, step)
        if self.left:
            self._cut_off(outcome, step)
        self._owe(offered, step)
        for p, scaler in self.scalers.items():
            metric = self._metric(p, scaler, outcome, offered)
            scaler.observe(end, step, metric, self._uneven(p, scaler, offered))
        for s, scaler in self.tables.items():
            used = system.used[s] / system.capacity[s] * 100 if system.capacity[s] else 0.0
            wanted = system.use[s] * 100
            scaler.observe(end, step, max(used, min(wanted, 1000.0)))
        for s, table in self.on_demand.items():
            system.capacity[s] = table.capacity(end, system.used[s])
        self._timeouts(outcome)
        for i, action in enumerate(model.actions):
            if action.external:
                self.failing[i] = 1 - outcome.kept[i]
                self.trying.failed(i, self.failing[i], step)
        if series is not None:
            self._record(series, base, offered, outcome)

    def _step_cold(
        self, refill: Refill, since: float, offered: list[float], attempts: list[float], step: float
    ) -> Outcome:
        """Step the system while its cache fills, in parts as short as that is quick.

        The first seconds decide how long the database's queue gets, and the queue how long the
        cache stays empty.
        """
        system = self.system
        ends = since + step
        each: list[tuple[float, Outcome]] = []
        while ends - since > 1e-6 * step:
            part = max((refill.done + refill.late) * _FINER, step / _FINEST)
            part = min(part, ends - since)
            system.warmth = refill.cold(part)
            if system.warmth < 1e-3:
                system.warmth = 0.0
                if since == ends - step:  # as good as new
                    part = step
            each.append((part / step, system.step(offered, part)))
            since += part
            found = system.misses(attempts)
            refill.let_in(since, part * found.let_in, part * found.coming,
                          found.in_line, found.at_work)  # fmt: skip
        return each[0][1] if len(each) == 1 else _joined(each)

    def _step(self, offered: list[float], step: float) -> Outcome:
        """Step the system, or repeat the last outcome when nothing has changed since.

        A step only depends on the state it starts from and on what arrives, so in the flat
        parts of a profile, once queues and credits stand still, its result is known.
        """
        system = self.system
        state = [
            step, system.warmth, *offered, *system.ready, *system.factor, *system.slower,
            *system.capacity, *system.blind, *system.credits, *system.level, *system.crowd,
            *system.inside,
        ]  # fmt: skip
        last = self.last
        alike = not any(system.older) and not any(system.parts)
        if last is not None and alike and _same(state, last[0]):
            kept = last[1]
            return Outcome(list(kept.served), list(kept.kept), list(kept.mean),
                           list(kept.variance))  # fmt: skip
        outcome = system.step(offered, step)
        self.last = (
            state,
            Outcome(list(outcome.served), list(outcome.kept), list(outcome.mean),
                    list(outcome.variance)),
        )  # fmt: skip
        return outcome

    def _starved(self, attempts: list[float]) -> None:
        """Slow work from a queue down when the requests that fill the queue fail."""
        for i, action in enumerate(self.model.actions):
            if not action.queues:
                continue
            arriving = lost = 0.0
            for j, other in enumerate(self.model.actions):
                if other.external and other.feeds & action.queues:
                    arriving += attempts[j]
                    lost += attempts[j] * self.failing[j]
            if arriving > 0:
                attempts[i] *= 1 - lost / arriving

    def _owe(self, offered: Sequence[float], step: float) -> None:
        """Keep the events a function could not start yet; they wait in its queue."""
        system = self.system
        for p, pool in enumerate(self.model.pools):
            elastic = pool.group.elastic
            if elastic is None or elastic.kind != "function" or not pool.backlog_only:
                continue
            for i, action in enumerate(self.model.actions):
                if action.handler == p:
                    self.owed[i] = offered[i] * step * system.crowd[p]

    def _share_out(
        self, p: int, ready: float, offered: Sequence[float], now: float, step: float
    ) -> None:
        """Change a pool's instances, and give each the share that its balancer gives it."""
        spreading = self.spread.get(p)
        if spreading is None:
            self._resize(p, ready)
            return
        gone = {
            e.zone for e in self.happenings if e.zone and p in e.pools and e.start <= now < e.end
        }
        # With the instances of a zone gone, those of the others stay as many as they are.
        there = self.fleet[p] if gone else ready
        before, self.load[p] = self.load[p], self._arriving(p, offered)
        grown = self.load[p] / before if before > 0 else 1.0
        shares = spreading.step(now, step, there, grown, gone)
        if len(shares) < 2 and not self.system.parts[p]:
            self._resize(p, ready)
            return
        pool = self.model.pools[p]
        fresh = {s: self._fresh(p, s) for s in pool.stations
                 if self.model.stations[s].burst is not None}  # fmt: skip
        self.system.split(p, shares, fresh)

    def _arriving(self, p: int, offered: Sequence[float]) -> float:
        """Return the events a second that a pool handles or works on."""
        at_work = {a for s in self.model.pools[p].stations for a in self.model.stations[s].work}
        return sum(
            rate for i, rate in enumerate(offered)
            if self.model.actions[i].handler == p or i in at_work
        )  # fmt: skip

    def _cut_off(self, outcome: Outcome, step: float) -> None:
        """Fail the requests that take longer than an instance waits for them when it leaves."""
        for p, left in self.left.items():
            for i, action in enumerate(self.model.actions):
                if action.handler != p or not action.external:
                    continue
                seconds = longer_than(
                    outcome.mean[i] / 1000, outcome.variance[i] / 1e6, self.leaving[p].drain
                )
                share = min(left / (self.fleet[p] + left) * seconds / step, 1.0)
                outcome.kept[i] *= 1 - share
                outcome.served[i] *= 1 - share

    def _resize(self, p: int, ready: float) -> None:
        """Change a pool's instances; new ones start with their own credits."""
        system = self.system
        before = system.ready[p]
        if ready == before:
            return
        ratio = before / ready if ready > 0 else 1.0
        for s in self.model.pools[p].stations:
            if self.model.stations[s].burst is not None and ratio < 1:
                system.credits[s] = system.credits[s] * ratio + self._fresh(p, s) * (1 - ratio)
        system.resize(p, ready)

    def _fresh(self, p: int, s: int) -> float:
        """Return the credits a new instance starts with."""
        station = self.model.stations[s]
        sizes = self.model.pools[p].group.cpu_credits
        if station.burst is None:
            return 0.0
        if station.dimension == "cpu_ms_per_s" and sizes is not None:
            return sizes.initial * 60_000
        return station.burst.credits

    def _prepare(self, now: float, offered: Sequence[float], step: float) -> None:
        """Apply events, cache warmth and the capacity of serverless platforms."""
        system = self.system
        for p in range(len(self.model.pools)):
            system.factor[p] = system.slower[p] = 1.0
            system.blind[p] = 0.0
        for event in self.happenings:
            for p in event.pools:
                given = self.model.pools[p].group.dispatch
                health = given.health if given is not None else None
                # An instance that is back gets nothing before it has passed its checks.
                late = health.admits if health is not None and 0 < event.capacity < 1 else 0.0
                if event.start <= now < event.end + late:
                    system.factor[p] *= event.capacity
                    if self.fleet[p] * event.capacity >= 1:
                        found = blind(given, event.start, event.end, event.capacity, now, step)
                        system.blind[p] = 1 - (1 - system.blind[p]) * (1 - found)
                if event.start <= now < event.end:
                    system.slower[p] *= event.slower
        for p, pool in enumerate(self.model.pools):
            system.speed[p] = system.factor[p]
            if pool.group.elastic is None and p not in self.node_pools:
                self._lose(p, offered, now, step)
        cold = self.cold_cache
        system.warmth = 0.0
        if cold is not None and now >= cold.at:
            if self.refill is None:
                (asks, usual), share = system.usual_misses(), cold.popularity
                popularity = share if share is not None else value_of("cache.popularity")
                if share is None:
                    self.model.facts.add("cache.popularity")
                self.refill = Refill(max(cold.warms_in, 1.0), usual, popularity, asks)
            system.warmth = 1.0  # worked out in small steps by _step_cold
        for p, pool in enumerate(self.model.pools):
            elastic = pool.group.elastic
            if elastic is None:
                continue
            if elastic.kind == "container":
                self._containers(p, now, offered, step)
            elif elastic.kind == "acu":
                self._acus(p, step)

    def _lose(self, p: int, offered: Sequence[float], now: float, step: float) -> None:
        """Take away the instances an event takes; the last one works slower instead."""
        there = self.fleet[p] * self.system.factor[p]
        serving = min(max(there, 1.0), self.fleet[p])
        self.system.speed[p] = there / serving
        self._share_out(p, serving, offered, now, step)

    def _containers(self, p: int, now: float, offered: Sequence[float], step: float) -> None:
        """Run as many instances as the requests in progress and their CPU need."""
        system, pool = self.system, self.model.pools[p]
        elastic = pool.group.elastic
        if elastic is None:
            return
        here = [i for i, a in enumerate(self.model.actions) if a.handler == p]
        at_once = sum(offered[i] * system.at_rest[i] / 1000 for i in here)
        need = at_once / ((pool.group.concurrency or 1.0) * elastic.share)
        if pool.cpu is not None:
            each = system.capacity[pool.cpu]
            busy = sum(offered[a] * u for a, u in self.model.stations[pool.cpu].work.items())
            need = max(need, busy / (each * elastic.share))
        before = system.ready[p]
        room = before + elastic.grow * step if elastic.grow is not None else math.inf
        wanted = min(max(math.ceil(need - 1e-9), elastic.low, 1.0), elastic.high, max(room, 1.0))
        recent = self.kept_warm.setdefault(p, deque())
        recent.append((now, wanted))
        while recent and recent[0][0] < now - value_of("run.idle_s"):
            recent.popleft()
        warm = max(w for _, w in recent)
        new = max(0.0, wanted - before)
        self.elastic_paid[p] = max(wanted, elastic.low)
        self._resize(p, warm)
        starting = min(1.0, new / wanted * min(1.0, pool.group.cold_start_ms / 1000 / step))
        system.cold[p] = (starting, pool.group.cold_start_ms)
        system.worker_use[p] = system.occupied[p] = need * elastic.share / elastic.high

    def _acus(self, p: int, step: float) -> None:
        """Grow or shrink a serverless database at the speed that was measured for it."""
        system, pool = self.system, self.model.pools[p]
        elastic = pool.group.elastic
        if elastic is None or elastic.doubling_s is None:
            return
        busiest = max(
            (system.use[s] for s in pool.stations if self.model.stations[s].kind == "queue"),
            default=0.0,
        )
        now = system.ready[p]
        wanted = min(max(now * busiest / elastic.share, elastic.low), elastic.high)
        most = now * 2 ** (step / elastic.doubling_s)
        least = now * 0.5 ** (step / elastic.doubling_s)
        self._resize(p, max(min(max(wanted, least), most, elastic.high), elastic.low))
        self.elastic_paid[p] = system.ready[p]
        system.worker_use[p] = system.occupied[p] = (
            system.ready[p] * min(busiest, 1.0) / elastic.high
        )

    def _metric(self, p: int, scaler: Scaler, outcome: Outcome, offered: Sequence[float]) -> float:
        """Return the metric a pool scales on, per instance that counts."""
        system, pool = self.system, self.model.pools[p]
        ready, warm = system.ready[p], scaler.warm(0.0)
        name = scaler.rule.metric
        here = [i for i, a in enumerate(self.model.actions) if a.handler == p]
        if name == "cpu":
            if pool.cpu is None:
                return 0.0
            # A CPU cannot be more than fully used, which is why one reading adds only so many.
            used = system.used[pool.cpu] / (system.capacity[pool.cpu] * ready)
            asked = pool.group.vcpus_requested
            whole = asked * 1000 / system.capacity[pool.cpu] if asked else 1.0
            return min(used, 1.0) / whole * 100
        if name == "memory":
            uses = [
                system.use[s]
                for s in pool.stations
                if self.model.stations[s].dimension == "memory_mb"
            ]
            asked, limit = pool.group.memory_requested, pool.group.memory
            whole = asked / limit if asked and limit else 1.0
            return min(max(uses, default=0.0), 1.0) / whole * 100
        if name == "requests":
            arriving = sum(offered[i] for i in here)
            if not here:
                arriving = max(
                    (
                        sum(offered[a] * v for a, v in self.model.stations[s].visits.items())
                        for s in pool.stations
                    ),
                    default=0.0,
                )
            return arriving / max(warm, 1e-9)
        if name == "concurrency":
            return sum(outcome.served[i] * system.inside[i] / 1000 for i in here) / max(ready, 1e-9)
        waiting = self._waiting(p)
        if pool.workers is not None:  # a queue doesn't count the messages that are worked on
            waiting -= system.occupied[p] * pool.workers * ready
        return max(waiting, 0.0) / max(ready, 1e-9)

    def _uneven(self, p: int, scaler: Scaler, offered: Sequence[float]) -> float:
        """Return the relative variance by chance of a second of the CPU's use.

        The work that comes in a time is a sum over random requests, so its variance is their
        number times the average square of their work.
        """
        cpu = self.model.pools[p].cpu
        if cpu is None or scaler.rule.metric != "cpu" or self.system.use[cpu] >= 1:
            return 0.0
        visits, _, spread = self.model.stations[cpu].mixed(list(offered))
        return (1 + spread) / visits if visits > 0 else 0.0

    def _waiting(self, p: int) -> float:
        """Return the events waiting for a pool."""
        system, pool = self.system, self.model.pools[p]
        elastic = pool.group.elastic
        if elastic is not None and elastic.kind == "function":
            return sum(self.owed[i] for i, a in enumerate(self.model.actions) if a.handler == p)
        if pool.workers is not None:
            return system.crowd[p] * system.ready[p]
        return max((system.level[s] for s in pool.stations), default=0.0) * system.ready[p]

    def _timeouts(self, outcome: Outcome) -> None:
        """Count requests that outlast their caller's patience as failed."""
        limit = self.system.patience_s * 1000
        for i, action in enumerate(self.model.actions):
            mean, variance = outcome.mean[i], outcome.variance[i]
            if not action.external or i in self.system.shed or variance <= 0:
                continue
            if mean + 8 * math.sqrt(variance) >= limit:
                outcome.kept[i] *= gamma_share(mean, variance, limit)

    # Recording ---------------------------------------------------------------------------------

    def _record(
        self,
        series: Series,
        base: Sequence[float],
        offered: Sequence[float],
        outcome: Outcome,
    ) -> None:
        system = self.system
        for i, columns in enumerate(series.by_action):
            asked = (base[i], offered[i], outcome.kept[i], outcome.served[i], outcome.mean[i],
                     outcome.variance[i])  # fmt: skip
            last = self.recorded[i]
            if last is None or last[0] != asked:  # it stays the same in the flat parts
                last = self.recorded[i] = (asked, self._figures(i, *asked))
            for column, value in zip(columns, last[1], strict=True):
                column.append(value)
        for i, parts in self.beside.items():
            times = system.leg_times(i, parts)
            for leg, each in zip(series.beside[i], times, strict=True):
                leg.append(each)
        for p, column in series.uneven.items():
            most, why = _unlike(system.parts[p])
            if most > max(column, default=1.0):
                series.why[p] = why
            column.append(most)
            series.blind[p].append(system.blind[p])
        for p, pool in enumerate(self.model.pools):
            scaler = self.scalers.get(p)
            series.ready[p].append(system.ready[p])
            series.door_wobble[p].append(system.door_wobble[p])
            elastic = pool.group.elastic
            if scaler is not None:
                still = self.leaving[p].still(self.at) if p in self.leaving else 0.0
                series.paid[p].append(scaler.wanted + still)
                if isinstance(scaler.hosts, Hosts):
                    series.hosts[p].append(scaler.hosts.paid)
            elif p in self.node_pools:
                nodes, n = self.node_pools[p]
                series.paid[p].append(float(nodes.paid[n]))
            elif elastic is not None and elastic.kind != "function":
                series.paid[p].append(self.elastic_paid[p])
            else:
                series.paid[p].append(self.fleet[p] if elastic is None else system.ready[p])
            if p in series.hosts and scaler is None and pool.group.hosts is not None:
                series.hosts[p].append(pool.group.hosts.count)
            if p in series.worker_use:
                series.worker_use[p].append(system.worker_use[p])
            if p in series.occupied:
                series.occupied[p].append(system.occupied[p])
            if p in series.cold:
                series.cold[p].append(system.cold[p][0])
            if p in series.age:
                waiting = self._waiting(p)
                here = [i for i, a in enumerate(self.model.actions) if a.handler == p]
                rate = sum(outcome.served[i] for i in here)
                series.waiting[p].append(waiting)
                series.age[p].append(waiting / rate if rate > 0 else 0.0)
        for s, station in enumerate(self.model.stations):
            series.use[s].append(min(system.use[s], 1e6))
            series.lost[s].append(system.lost[s])
            series.wobble[s].append(system.wobble[s])
            if s in series.credits and station.burst is not None:
                full = station.burst.credits
                if station.kind == "rate":
                    full = system.capacity[s] * full / max(station.burst.baseline, 1e-9)
                series.credits[s].append(system.credits[s] / full if full > 0 else 1.0)
            if s in series.surplus:
                series.surplus[s].append(system.surplus[s])
            if s in series.capacity:
                series.capacity[s].append(system.capacity[s])

    def _figures(
        self, i: int, base: float, offered: float, kept: float, served: float, mean: float,
        spread: float,
    ) -> tuple[float, ...]:  # fmt: skip
        """Return an action's figures of one step, in the order of :attr:`Series.by_action`."""
        limit = self.system.patience_s * 1000
        if not self.model.actions[i].external:
            return base, offered, served, 0.0, mean, *self._levels(i, mean, spread)
        failing = (1 - kept) ** (self.retries + 1)
        if mean > limit:
            mean, spread = limit, 0.0
        within = (min(q, limit) for q in self._levels(i, mean, spread))
        return base, offered, base * (1 - failing), failing, mean, *within

    def _levels(self, i: int, mean: float, spread: float) -> list[float]:
        """Return the percentiles of a time with this average and variance.

        The two say enough of most times. Not of a few long waits among many short times, behind a
        heavy request or at a CPU limit. There the whole distribution is worked out for some of the
        moments, and those like them are taken to be off by as much.
        """
        found = time_quantiles(mean, spread, _LEVELS)
        if spread <= 0:
            return found
        system, action = self.system, self.system.seen[i]
        odd = any(
            leg.station >= 0
            and (system.busy[leg.station].pauses or system.busy[leg.station].wait_shape)
            for leg in action.legs
        )
        unlike = action.handler >= 0 and bool(system.parts[action.handler])
        if not odd and not unlike:
            halves = halves_of(action, i, self.model.stations, system.conditions())
            return found if halves is None else halves.quantiles(mean, _LEVELS)
        # The more kinds of instances there are, the longer one distribution takes to work out.
        near = 5 if unlike else 10
        like = (i, round(near * math.log(mean)), round(near * math.log(spread)))
        off = self.shapes.get(like)
        if off is None and not odd:
            now = system.conditions()
            kinds = [
                (share, *moments(action, i, self.model.stations, one)[:2])
                for share, one in now.views.get(action.handler, ())
            ]
            real = mixed_quantiles(kinds, _LEVELS)
            known = gamma_quantiles(*moments(action, i, self.model.stations, now)[:2], _LEVELS)
            off = self.shapes[like] = [a / max(b, 1e-9) for a, b in zip(real, known, strict=True)]
        elif off is None:
            whole = distribution(action, i, self.model.stations, system.conditions())
            known = time_quantiles(whole.mean, whole.variance, _LEVELS)
            real = percentiles(whole, _LEVELS)
            off = self.shapes[like] = [a / max(b, 1e-9) for a, b in zip(real, known, strict=True)]
        return list(accumulate((a * b for a, b in zip(found, off, strict=True)), max))


def _unlike(parts: Sequence[Part]) -> tuple[float, str]:
    """Return the load of the busiest instance over the average one, and why it has more."""
    count = sum(part.count for part in parts)
    if not parts or count <= 0:
        return 1.0, ""
    busiest = max(parts, key=lambda part: part.load / part.count)
    most = busiest.load / busiest.count * count
    if any("/" in part.key for part in parts):
        return most, "new"
    if "#" in busiest.key:
        return most, "clients"
    return most, "zone"


def _admitted(pool: Pool) -> float:
    """Return the seconds a new instance waits for the checks of its balancer."""
    given = pool.group.dispatch
    return given.health.admits_new if given is not None and given.health is not None else 0.0


def simulate(
    model: LoadModel,
    curve: Curve,
    *,
    per_action: Mapping[int, Curve] | None = None,
    happenings: Sequence[Happening] = (),
    cold_cache: ColdCacheDef | None = None,
) -> Run:
    """Run ``model`` through ``curve``.

    Args:
        model: The model.
        curve: The multipliers of every action.
        per_action: Curves of actions that have their own, by position, with the same steps.
        happenings: Things that go wrong on the way.
        cold_cache: When a cache starts empty.
    """
    curves = [(per_action or {}).get(i, curve) for i in range(len(model.actions))]
    run = _Simulation(model, curves, happenings, cold_cache)
    step, count = curve.step_s, len(curve.values)
    table = [list(row) for row in zip(*(c.values for c in curves), strict=True)] if curves else []
    if not table:
        table = [[] for _ in range(count)]
    _credits_at_rest(run, table if curve.repeats else table[:1])
    events, cold = run.happenings, run.cold_cache
    run.happenings, run.cold_cache = (), None
    if curve.repeats and len(set(curve.values)) > 1:
        for n in range(count):
            run.advance((n - count) * step, step, table[n], None)
    else:
        quiet = max(step, _SETTLE_S / _SETTLE_STEPS)
        steps = round(_SETTLE_S / quiet)
        for n in range(steps):
            run.advance((n - steps) * quiet, quiet, table[0], None)
    run.happenings, run.cold_cache = events, cold
    series = Series.of(model)
    for scaler in [*run.scalers.values(), *run.tables.values()]:
        scaler.changes.clear()
    times = [n * step for n in range(count)]
    for n in range(count):
        run.advance(times[n], step, table[n], series)
    look_ahead(model, series, step)
    return Run(
        step,
        times,
        series,
        {p: s.changes for p, s in run.scalers.items()},
        {s: t.changes for s, t in run.tables.items()},
    )


def _credits_at_rest(run: _Simulation, table: Sequence[Sequence[float]]) -> None:
    """Start with full credits where the usual load leaves some over, else with none."""
    model, system = run.model, run.system
    rows = len(table)
    if not rows or not model.actions:
        return
    rates = [
        a.rate * math.fsum(row[i] for row in table) / rows for i, a in enumerate(model.actions)
    ]
    for s, station in enumerate(model.stations):
        if station.burst is None or station.kind != "queue":
            continue
        count = system.ready[station.pool] if station.per_instance else 1.0
        used = sum(rates[a] * units for a, units in station.work.items())
        if used >= station.burst.baseline * count:
            system.credits[s] = 0.0
