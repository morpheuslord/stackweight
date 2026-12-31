"""Step a model through a load profile.

Each step takes the profile's multiplier, adds the retries of the last step's failures, moves
every queue, credit balance and quota (:class:`~stackweight.timeline.system.System`), then lets
the autoscalers look at the metrics. The state at the start is that of a system that has been
running: a repeating profile is run through once before anything is recorded, and any other
first runs for some hours at its opening level.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections import deque
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from itertools import accumulate
from typing import Final, NamedTuple

from stackweight.estimate.serving import (
    BY_REQUEST,
    CLOUD_RUN_STEP_S,
    idle_instances,
    serving_instances,
)
from stackweight.timeline.ahead import Beside, look_ahead
from stackweight.timeline.apart import Part
from stackweight.timeline.calendar import MONDAY, Agenda, Clock, agenda_of
from stackweight.timeline.capacity_provider import ManagedHosts, TaskShare
from stackweight.timeline.carried import needed_containers
from stackweight.timeline.certainty import CERTAIN_BELOW
from stackweight.timeline.distribution import (
    gamma_quantiles,
    gamma_share,
    mixed_quantiles,
    percentiles,
    time_quantiles,
)
from stackweight.timeline.facts import value_of
from stackweight.timeline.finer import (
    CALM_S,
    MOVING_S,
    QUICK_S,
    STILL_S,
    Rows,
    alike,
    join_parts,
    rows_of,
    spread_out,
)
from stackweight.timeline.hits import halves_of
from stackweight.timeline.jobs import JobStarter
from stackweight.timeline.leaving import Leaving, blind, longer_than, share_of_gone
from stackweight.timeline.model import Growth, LoadModel, Pool
from stackweight.timeline.nodes import ClusterNodes, Share
from stackweight.timeline.pace import Mover, Others, Pace
from stackweight.timeline.parts import Division, Shown, Split, parts_of, shown
from stackweight.timeline.profiles import Curve
from stackweight.timeline.readers.aws_functions import Kept
from stackweight.timeline.refill import Refill
from stackweight.timeline.respond import Busy, Conditions, distribution, moments
from stackweight.timeline.retrying import Retries
from stackweight.timeline.scaler import Hosts, Room, Scaler, Watch
from stackweight.timeline.scaling import Scaling
from stackweight.timeline.schema import ColdCacheDef
from stackweight.timeline.signals import Signals
from stackweight.timeline.spreading import Spreading
from stackweight.timeline.stands import Change, Stand
from stackweight.timeline.system import Outcome, System
from stackweight.timeline.tables import Decreases, TableScaler

__all__ = ["Happening", "Run", "Series", "simulate"]

_LEVELS: Final = (0.5, 0.95, 0.99)
_SETTLE_S: Final = 3 * 3600.0
_SETTLE_STEPS: Final = 600
_AT_EASE: Final = 0.87
"""How full anything may be while a few steps are played as one. Between them the times are taken to
change evenly; above this they bend by more than half a percent within five minutes of a day."""
_FOLLOWS_S: Final = 1800.0
"""How long after a jump of the load every step is played, for what a group still does then."""
_SOON_S: Final = 6.0
"""How long requests may be in a queue then: a longer one is a backlog that is worked off."""
_ROUGH_S: Final = 300.0
"""How long the steps are of a profile that is played before the one that counts."""
_CLOSE_S: Final = 3600.0
"""The end of it that is played as the one that counts is, for what waits when that begins."""
_LEARNS: Final = 3
"""Times a profile is played before the one that counts when a group forecasts its load. A day in
which the group was too small teaches less than there was to do, the next one more."""
_TURNS: Final = 0.05
"""By how much the load has to change within a part for it to be played in shorter ones."""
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
    interrupt: float = 0.0
    """The share of their spot instances that the provider takes away when it starts."""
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
        paid: The most instances paid for at a moment of the step, by pool.
        billed: Those paid for on average over the step, by pool.
        hosts: Machines paid for behind a pool's containers.
        hosts_billed: The same on average over the step.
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
        kept: Environments that are prepared ahead and paid for, by pool of a function.
        beyond_kept: Share of its requests that they don't take, by the same pools.
        refused: Share of the requests refused for want of a run, by pool of a function.
        serving: Instances that have a request, by pool of a platform that runs them for requests.
        idle: Instances of the least number there are that have none, by the same pools.
        wobble: How much of the queue at each station is chance.
        door_wobble: The same of the queue for a place, by pool.
        watched: What the scaling of a group made of each step, by pool that has one.
        split: What joins the parts of an action that goes to several groups, by position.
        whole: What :meth:`shown` found, once it was asked.
        uneven: The load of the busiest instance over that of an average one, by pool where some
            instances get more than others.
        why: Why they do at the worst moment: ``zone``, ``new``, ``weights`` or ``clients``.
        blind: Share of the requests that go to instances which are gone, by pool where a balancer
            has to notice that.
        stands: Where the instances of a group are, by pool that scales by rules or is of nodes.
        units: The same for the throughput of tables, by station.
        machines: The same for the machines under containers, by the address of their group.
        prepared: The same for the environments a function keeps ready, by pool.
        beside: By action, for each of its parts that shares a CPU: how long it took.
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
    watched: dict[int, list[Watch]]
    beside: dict[int, list[list[Beside]]]
    split: dict[int, Split] = field(default_factory=dict)
    whole: list[Shown] | None = None
    uneven: dict[int, list[float]] = field(default_factory=dict)
    why: dict[int, str] = field(default_factory=dict)
    blind: dict[int, list[float]] = field(default_factory=dict)
    billed: list[list[float]] = field(default_factory=list)
    hosts_billed: dict[int, list[float]] = field(default_factory=dict)
    kept: dict[int, list[float]] = field(default_factory=dict)
    beyond_kept: dict[int, list[float]] = field(default_factory=dict)
    stands: dict[int, list[Stand]] = field(default_factory=dict)
    units: dict[int, list[Stand]] = field(default_factory=dict)
    machines: dict[str, list[Stand]] = field(default_factory=dict)
    prepared: dict[int, list[Stand]] = field(default_factory=dict)
    refused: dict[int, list[float]] = field(default_factory=dict)
    serving: dict[int, list[float]] = field(default_factory=dict)
    idle: dict[int, list[float]] = field(default_factory=dict)

    @property
    def by_action(self) -> list[tuple[list[float], ...]]:
        """The figures of each action, one list per figure."""
        figures = (
            *(self.offered, self.attempts, self.served, self.errors),
            *(self.mean, self.p50, self.p95, self.p99),
        )
        return list(zip(*figures, strict=True))

    def shown(self, model: LoadModel) -> list[Shown]:
        """Return the actions as people know them: one that goes to several groups is one."""
        if self.whole is None:
            self.whole = shown(model, self.by_action, self.split)
        return self.whole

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
            hosts={p: [] for p in pools if _has_hosts(model.pools[p])},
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
            watched={},
            beside={i: [[] for _ in legs] for i, legs in _side_by_side(model).items()},
            split={i: Split() for found in parts_of(model).values() for i in found},
            uneven={p: [] for p in handed},
            blind={p: [] for p in handed},
            billed=per(pools),
            hosts_billed={p: [] for p in pools if _has_hosts(model.pools[p])},
            kept={p: [] for p in _keepers(model)},
            beyond_kept={p: [] for p in _keepers(model)},
            refused={p: [] for p in pools if _refuses(model.pools[p])},
            serving={p: [] for p in pools if _runs_containers(model.pools[p])},
            idle={p: [] for p in pools if _runs_containers(model.pools[p])},
        )


def _has_hosts(pool: Pool) -> bool:
    return pool.group.hosts is not None or pool.group.managed is not None


def _runs_containers(pool: Pool) -> bool:
    return pool.group.elastic is not None and pool.group.elastic.kind == "container"


def _refuses(pool: Pool) -> bool:
    """Whether it refuses requests that find no free run; work from a queue waits."""
    elastic = pool.group.elastic
    return elastic is not None and elastic.kind == "function" and not pool.backlog_only


def _keepers(model: LoadModel) -> dict[int, Kept]:
    """Return what functions keep ready, by pool."""
    each = ((p, pool.group.elastic) for p, pool in enumerate(model.pools))
    return {p: e.kept for p, e in each if e is not None and e.kept is not None}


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
                if leg.station >= 0 and model.stations[leg.station].order in ("shared", "sliced")
                and model.stations[leg.station].kind == "queue"
            ]  # fmt: skip
            if legs:
                out[i] = legs
    return out


def _at_work(model: LoadModel) -> list[set[int]]:
    """Return the actions that each pool works on."""
    return [{a for s in pool.stations for a in model.stations[s].work} for pool in model.pools]


def _changes(model: LoadModel, station: int) -> bool:
    found = model.stations[station]
    return found.autoscale is not None or found.grows is not None


class Luck(NamedTuple):
    """Three plays of a load, maybe with longer steps than the run they belong to.

    Attributes:
        usual: Scaling notices a rise after the average time.
        early: Before nine of ten times.
        late: After nine of ten.
        by_chance: The actions at groups that chance may have given another count before.
    """

    usual: Series
    early: Series
    late: Series
    by_chance: frozenset[int] = frozenset()


@dataclass(slots=True)
class Run:
    """The outcome of a simulation.

    Attributes:
        step_s: Length of a step.
        times: The start of each step, in seconds.
        series: Figures per step.
        changes: Changes of the instance count, by pool.
        table_changes: Changes of a table's provisioned capacity, by station.
        node_changes: Changes of the nodes of a pool, by pool.
        interrupted: Spot instances that the provider took away, by pool.
        happenings: What goes wrong on the way.
        healed: When a group had other instances for those an event took, by pool and event.
        machine_changes: Changes of the machines under containers, by the address of their group.
        luck: The figures of the same load when scaling notices it early, and when late, where that
            makes a difference.
        differ: The pools to which chance may have given another count before the run began, and
            how (:meth:`~stackweight.timeline.scaler.Scaler.differs`).
    """

    step_s: float
    times: list[float]
    series: Series
    changes: dict[int, list[Change]]
    table_changes: dict[int, list[Change]]
    node_changes: dict[int, list[Change]] = field(default_factory=dict)
    interrupted: dict[int, list[Change]] = field(default_factory=dict)
    happenings: Sequence[Happening] = ()
    machine_changes: dict[str, list[Change]] = field(default_factory=dict)
    healed: dict[tuple[int, Happening], float] = field(default_factory=dict)
    luck: Luck | None = None
    differ: Mapping[int, str] = field(default_factory=dict)

    def wait_for_scaling(self, model: LoadModel) -> dict[int, float]:
        """Return the pools with a limit close to full where instances are added for it.

        How long requests wait then depends on when that is noticed. With each comes the last
        second at which one of its limits is so full.
        """
        series, out = self.series, dict[int, float]()
        grows = {p for p, changes in self.changes.items() if any(map(_notices, changes))}
        tables = {s for s, changes in self.table_changes.items() if any(map(_notices, changes))}
        limits = [
            (at.pool, series.use[s]) for s, at in enumerate(model.stations)
            if at.pool in grows or s in tables
        ]  # fmt: skip
        limits += [(p, use) for p, use in series.worker_use.items() if p in grows]
        for p, use in limits:
            if max(use, default=0.0) >= CERTAIN_BELOW:
                last = max(n for n, share in enumerate(use) if share >= CERTAIN_BELOW)
                out[p] = max(out.get(p, 0.0), self.times[last] + self.step_s)
        return out


def _notices(change: Change) -> bool:
    """Whether instances were added because a metric asked for them."""
    return change.after > change.before and change.why not in ("plan", "forecast")


@dataclass(slots=True)
class _OnDemand:
    """A table or stream on demand: it serves up to twice its last peak at once."""

    first: float
    growth: Growth
    recent: deque[tuple[float, float]] = field(default_factory=deque)
    peak: float = 0.0

    def capacity(self, now: float, used: float) -> float:
        self.recent.append((now, used))
        while self.recent and self.recent[0][0] < now - self.growth.after:
            self.peak = max(self.peak, self.recent.popleft()[1])
        return min(self.growth.most, max(self.first, self.peak * self.growth.times))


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


@dataclass(frozen=True, slots=True)
class _Timing:
    """When the simulation takes place: its clock, its first and last second, and its period.

    ``luck`` is that of the scaling: how much later than on average it looks.
    """

    clock: Clock
    begin: float
    end: float
    repeats: float
    luck: float = 0.0

    def agenda(self, rule: Scaling) -> Agenda:
        """Lay a group's plans over it."""
        if not rule.plans:
            return Agenda()
        return agenda_of(rule.plans, self.clock, self.begin, self.end)


class _Simulation:
    def __init__(
        self,
        model: LoadModel,
        curves: Sequence[Curve],
        happenings: Sequence[Happening],
        cold_cache: ColdCacheDef | None,
        timing: _Timing,
        pace: Pace | None = None,
        others: Others | None = None,
    ) -> None:
        self.model = model
        self.pace = pace
        self.others = others
        self.curves = curves
        self.happenings = happenings
        self.cold_cache = cold_cache
        self.refill: Refill | None = None
        self.system = System(model)
        self.signals = Signals(model, self.system)
        self.at = 0.0
        self.scalers: dict[int, Scaler] = {}
        self.managed: dict[str, ManagedHosts] = {}
        self.nodes = [ClusterNodes.of(n, model.pools) for n in model.nodes]
        self.node_pools = {
            n.model.first + i: (n, i) for n in self.nodes for i in range(n.model.count)
        }
        for p, pool in enumerate(model.pools):
            rule = pool.group.scaling
            hosts: Room | None = self._room(p, pool)
            if rule is not None and rule.moves and p not in self.node_pools:
                start = min(max(pool.instances, rule.min), rule.max)
                dispatch = pool.group.dispatch
                kind = Scaler if rule.jobs is None else JobStarter
                scaler = kind(
                    rule, pool.group.ready_after + _admitted(pool), start, hosts=hosts,
                    drain=dispatch.drain if dispatch is not None else 0.0,
                    agenda=timing.agenda(rule), repeats=timing.repeats,
                    admits=_admitted(pool), phase=0.5, whole=rule.jobs is None,
                    luck=timing.luck,
                )  # fmt: skip
                self.scalers[p] = scaler
                self.system.ready[p] = scaler.ready
        self.machines = self._machines()
        self.starters = {p: s for p, s in self.scalers.items() if isinstance(s, JobStarter)}
        self.holding = {
            p for p, s in self.scalers.items() if s.rule.idle is not None and s.rule.idle.holds
        }
        self.failed: set[int] = set()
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
        self.cut: dict[int, tuple[float, float]] = {}
        """Seconds' worth of an action's requests that still have to fail, and at most which share
        of them at a time."""
        self.took: tuple[list[float], list[float]] | None = None
        """The response times of the last step and their variances, by action."""
        self.tables: dict[int, TableScaler] = {}
        self.instant: dict[int, Scaling] = {}
        self.on_demand: dict[int, _OnDemand] = {}
        for s, station in enumerate(model.stations):
            if station.autoscale is not None and station.autoscale.at_once:
                self.instant[s] = station.autoscale
            elif station.autoscale is not None:
                rule = station.autoscale
                start = min(max(station.capacity, rule.min), rule.max)
                apply = value_of("dynamodb.scale_apply_s")
                shared = next(
                    (t.decreases for n, t in self.tables.items()
                     if model.stations[n].pool == station.pool), Decreases()
                )  # fmt: skip
                table = TableScaler(
                    rule, apply, start, whole=False, agenda=timing.agenda(rule), phase=0.5,
                    decreases=shared, luck=timing.luck,
                )  # fmt: skip
                self.tables[s] = table
                self.system.capacity[s] = table.ready
            elif station.grows is not None:
                self.on_demand[s] = _OnDemand(station.capacity, station.grows)
        self.keepers: dict[int, Scaler] = {}
        for p, kept in _keepers(model).items():
            rule = kept.scaling
            if rule is not None and rule.moves:
                start = min(max(kept.count, rule.min), rule.max)
                ready_after = value_of("lambda.provisioned_ready_s")
                # All of what was asked for has to be there before any of it serves.
                ready_after += (rule.max - rule.min) / value_of("lambda.provisioned_per_min") * 60
                keeper = Scaler(rule, ready_after, start, agenda=timing.agenda(rule),
                                repeats=timing.repeats)  # fmt: skip
                self.keepers[p], self.system.kept[p] = keeper, keeper.ready
        self.elastic_paid = [p.instances for p in model.pools]
        self.is_paced = any(
            p.backlog_only and p.group.elastic is not None and p.group.elastic.grow is not None
            for p in model.pools
        )
        """Whether something grows by so many a minute while messages wait."""
        self.serving: dict[int, tuple[float, float]] = {}
        self.kept_warm: dict[int, deque[tuple[float, float]]] = {}
        self.quiet: dict[int, float] = {}
        self.healed: dict[tuple[int, Happening], float] = {}
        self.failing = [0.0] * len(model.actions)
        self.retries = model.clients.retries
        self.trying = Retries(len(model.actions), self.retries, model.clients.backoff)
        self.last: tuple[list[float], Outcome] | None = None
        self.came: Sequence[float] = [a.rate for a in model.actions]
        self.before: tuple[float, ...] = ()
        self.turned = -math.inf
        """When the load last changed at once, which a group takes some time to follow."""
        # Credits, serverless platforms and on-demand tables go by what the minutes before did.
        self.is_plain = not self.on_demand and all(
            [s.burst is None for s in model.stations]
            + [p.group.elastic is None for p in model.pools]
        )
        self.recorded: list[tuple[tuple[float, ...], tuple[float, ...]] | None]
        self.recorded = [None] * len(model.actions)
        self.beside = _side_by_side(model)
        self.parts = [
            tuple(i for i in found if not model.actions[i].is_aside)
            for found in parts_of(model).values()
        ]
        self.division = Division(model)
        self.works_on = [
            [i for i, a in enumerate(model.actions) if a.handler == p or i in at_work]
            for p, at_work in enumerate(_at_work(model))
        ]
        self.shapes: dict[tuple[int, ...], list[float]] = {}

    def _room(self, p: int, pool: Pool) -> Room | None:
        """Return the machines a pool's instances need: its own, or a cluster's nodes."""
        if pool.group.hosts is not None:
            return Hosts.of(pool.group.hosts)
        managed = pool.group.managed
        if managed is not None:
            hosts = self.managed.setdefault(managed.group, ManagedHosts(managed))
            hosts.wanted[p] = pool.instances / managed.per_host
            return TaskShare(hosts, p, managed.per_host)
        for nodes in self.nodes:
            if p in nodes.model.workloads.values() and nodes.pods.keys() >= set(pool.members):
                share = Share(nodes, pool.members)
                share.ask(-math.inf, pool.instances)
                return share
        return None

    def _machines(self) -> dict[str, Hosts | ManagedHosts]:
        """The machines under containers whose number can change, by the address of their group."""
        out: dict[str, Hosts | ManagedHosts] = {
            name: hosts for name, hosts in self.managed.items() if hosts.rule.moves
        }
        for p, scaler in self.scalers.items():
            hosts, given = scaler.hosts, self.model.pools[p].group.hosts
            if given is None or not isinstance(given.group, str) or not isinstance(hosts, Hosts):
                continue
            if hosts.most > hosts.fewest:
                out[given.group] = hosts
        return out

    # One step ---------------------------------------------------------------------------------

    def play(self, now: float, step: float, rows: Rows, series: Series | None) -> None:
        """Play a step, in parts where a group scales and the step is long.

        Args:
            now: When it starts.
            step: Its length.
            rows: The multipliers within it, each for an equal part.
            series: Where its figures go.
        """
        in_parts = bool(self.scalers or self.keepers or self.tables) or self.is_paced
        in_parts = in_parts or (self.others is not None and self.others.scales)
        each, at = step / len(rows), 0
        lengths: list[float] = []
        calm, quick = (max(1, int(most / each + 1e-6)) for most in (CALM_S, MOVING_S))
        if _turns(self.before, rows[:1]):
            self.turned = now
        while at < len(rows):
            part = rows[at : at + calm] if in_parts else rows
            if in_parts and self._hurries(now + at * each, part):
                part = part[:quick]
            count = len(part)
            row = part[0] if count == 1 else [math.fsum(c) / count for c in zip(*part, strict=True)]
            closer = any(s.is_quick for s in self.scalers.values())
            pieces = math.ceil(count * each / QUICK_S - 1e-6) if closer else 1
            length = count * each / pieces
            for n in range(pieces):
                self.advance(now + at * each + n * length, length, row, series)
            lengths += [length] * pieces
            at += count
            self.before = part[-1]
        if series is not None and len(lengths) > 1:
            join_parts(series, lengths, self.starters)

    def _hurries(self, now: float, part: Rows) -> bool:
        """Whether the load or the count of a group moves, here or elsewhere in the stack."""
        turned = _turns(self.before, part)
        if self.pace is not None:
            moving = None if turned else frozenset(self._moving())
            self.pace.times.append(now)
            self.pace.movers.append(moving)
            return turned or bool(moving)
        if turned or (self.others is not None and self.others.hurry(now)):
            return True
        return next(self._moving(), None) is not None

    def _moving(self) -> Iterator[Mover]:
        for kind, sizes in (("pool", self.scalers), ("kept", self.keepers), ("table", self.tables)):
            for n, scaler in sizes.items():
                if scaler.is_moving:
                    yield kind, n

    @property
    def fullest(self) -> float:
        """The use of the fullest limit in the last step."""
        return max([0.0, *self.system.use, *self.system.worker_use])

    @property
    def starts(self) -> list[float]:
        """When something goes wrong."""
        cold = [] if self.cold_cache is None else [self.cold_cache.at]
        return [*(event.start for event in self.happenings), *cold]

    def at_ease(self, now: float, step: float, rows: Rows) -> int:
        """Return how many steps from this one on may be played as one: nothing is near a limit."""
        system, groups = self.system, self.scalers or self.tables
        most = int((CALM_S if groups else STILL_S) / step + 1e-6)
        if most < 2 or not self.is_plain or now - self.turned < _FOLLOWS_S:
            return 1
        if _turns(self.before, rows) or any(s.ready <= 0 for s in self.scalers.values()):
            return 1
        fewer = max((self.fleet[p] / s.ready for p, s in self.scalers.items()), default=1.0)
        if fewer > 1 and self.fullest * fewer >= _AT_EASE:
            return 1  # the instances that are left may have too much to do
        most = min([most, *(int((at - now) / step + 1e-6) for at in self.starts)])
        eased = (
            most >= 2
            and self.fullest < _AT_EASE
            and not any(system.lost)
            and not any(system.older)
            and min([1.0, *system.wobble, *system.door_wobble]) > 1 - 1e-6
            and self._takes_turns() < _SOON_S
            and not any(s.is_moving for s in (*self.scalers.values(), *self.tables.values()))
        )
        return most if eased else 1

    def _takes_turns(self) -> float:
        """Return how long requests are at the station or group with the longest queue."""
        system, came, longest = self.system, self.came, 0.0
        for s, station in enumerate(self.model.stations):
            if station.kind == "queue" and system.level[s] > station.servers:
                visits = sum(came[a] * station.visits.get(a, 1.0) for a in station.work)
                count = system.ready[station.pool] if station.per_instance else 1.0
                longest = max(longest, system.level[s] * count / max(visits, 1e-9))
        for p, here in enumerate(self.signals.here):
            if system.crowd[p] > (self.model.pools[p].workers or 0.0):
                visits = sum(came[a] for a in here)
                longest = max(longest, system.crowd[p] * system.ready[p] / max(visits, 1e-9))
        return longest

    def advance(
        self, now: float, step: float, multipliers: Sequence[float], series: Series | None
    ) -> None:
        model, system = self.model, self.system
        self.at = now
        base = [a.rate * m for a, m in zip(model.actions, multipliers, strict=True)]
        if self.division.groups:
            self.division.divide(base, partial(self._down, now), system.ready)
        attempts = [
            self.trying.attempts(i, rate, step)
            if model.actions[i].external and not model.actions[i].is_copy
            else rate
            for i, rate in enumerate(base)
        ]
        self._try_elsewhere(base, attempts)
        self._starved(attempts)
        for hosts in self.managed.values():
            hosts.look(now)
        for scaler in self.scalers.values():
            scaler.arrive(now, step)
        for event in self.happenings:
            if event.interrupt > 0 and now <= event.start < now + step:
                for p in event.pools:
                    if p in self.scalers:
                        self.scalers[p].interrupt(event.start, event.interrupt)
        self.left.clear()
        for p, scaler in self.scalers.items():
            if p in self.leaving and scaler.ready < self.fleet[p]:
                self.left[p] = self.fleet[p] - scaler.ready
                self.leaving[p].leave(now, self.left[p])
            self.fleet[p] = scaler.serving if isinstance(scaler, JobStarter) else scaler.ready
        for p, (nodes, i) in self.node_pools.items():
            nodes.arrive(now + step / 2)
            system.ready[p] = float(nodes.ready[i])
            system.worker_use[p] = nodes.pressure(i)
        for s, scaler in self.tables.items():
            scaler.arrive(now, step)
            system.capacity[s] = scaler.ready
        for p, scaler in self.keepers.items():
            scaler.arrive(now, step)
            system.kept[p] = scaler.ready
        self._prepare(now, attempts, step)
        asked = [a + o / step for a, o in zip(attempts, self.signals.owed, strict=True)]
        offered = self._at_the_door(asked, step)
        end = now + step
        if self.refill is not None and self.cold_cache is not None:
            outcome = self._step_cold(
                self.refill, now - self.cold_cache.at, offered, attempts, step
            )
        else:
            outcome = self._step(offered, step)
        for i in self.failed:
            outcome.kept[i] = outcome.served[i] = 0.0
        self._cut_off(outcome, step)
        self._owe(offered, step)
        for p, scaler in self.scalers.items():
            rules = scaler.rules
            metrics = [self.signals.of(p, r, scaler.warm(r), outcome, asked) for r in rules]
            scaler.observe(end, step, metrics, [self.signals.uneven(p, r, offered) for r in rules])
        for p, scaler in self.keepers.items():
            scaler.observe(end, step, [
                self._kept_in_use(p) if r.metric == "places" else None for r in scaler.rules
            ])  # fmt: skip
        for s, scaler in self.tables.items():
            used = system.used[s] / system.capacity[s] * 100 if system.capacity[s] else 0.0
            scaler.observe(end, step, used)  # what is refused is not consumed
        for s, table in self.on_demand.items():
            system.capacity[s] = table.capacity(end, system.used[s])
        self._timeouts(outcome)
        for i, action in enumerate(model.actions):
            if action.external and not action.is_copy:
                self.failing[i] = 1 - outcome.kept[i]
                self.trying.failed(i, self.failing[i], step)
        self._bill(end, step, series)
        if series is not None:
            self._record(series, base, asked, outcome)

    def _bill(self, end: float, step: float, series: Series | None) -> None:
        """Note what was paid for in the step that ends now."""
        nodes = {id(n): n.bill(end) for n in self.nodes}
        managed = {name: hosts.bill(end) for name, hosts in self.managed.items()}
        for p, pool in enumerate(self.model.pools):
            elastic, scaler, hosts = pool.group.elastic, self.scalers.get(p), None
            if scaler is not None:
                most, seconds = scaler.bill(end)
                average = seconds / step
                if isinstance(scaler.hosts, Hosts):
                    hosts = scaler.hosts.bill(end)
            elif p in self.node_pools:
                of, n = self.node_pools[p]
                most, average = nodes[id(of)][n][0], nodes[id(of)][n][1] / step
            elif elastic is not None and elastic.kind != "function":
                most = average = self.elastic_paid[p]
            else:
                most = average = self.fleet[p] if elastic is None else self.system.ready[p]
            if series is None:
                continue
            series.paid[p].append(most)
            series.billed[p].append(average)
            if p in series.hosts and pool.group.hosts is not None:
                count = pool.group.hosts.count
                series.hosts[p].append(count if hosts is None else hosts[0])
                series.hosts_billed[p].append(count if hosts is None else hosts[1] / step)
            elif p in series.hosts and pool.group.managed is not None:
                machines, seconds = managed[pool.group.managed.group]
                series.hosts[p].append(machines)
                series.hosts_billed[p].append(seconds / step)

    def _kept_in_use(self, p: int) -> float | None:
        """Return how many percent of the prepared environments work; None when nothing comes.

        Lambda publishes no figure then, so its alarms don't act and the number stays.
        """
        system = self.system
        if system.kept[p] <= 0 or system.occupied[p] <= 0:
            return None
        elastic = self.model.pools[p].group.elastic
        busy = system.occupied[p] * (elastic.high if elastic is not None else 0.0)
        return min(busy * (1 - system.beyond_kept[p]) / system.kept[p], 1.0) * 100

    def _at_the_door(self, offered: list[float], step: float) -> list[float]:
        """Return what gets to the groups: nothing to one without a single instance.

        Messages stay in their queue then. Requests wait where something in front of the group
        holds them, and fail elsewhere. What waited comes in with the first instance.
        """
        out = list(offered)
        self.failed.clear()
        for p, door in self.signals.doors.items():
            if p in self.starters:
                self._hand_to_jobs(p, door, offered, out, step)
                continue
            if self.fleet[p] > 0 and self.system.factor[p] > 0:
                if door:
                    for i, waiting in door.items():
                        out[i] += waiting / step
                    door.clear()
                continue
            pool = self.model.pools[p]
            for i in self.signals.here[p]:
                out[i] = 0.0
                if pool.backlog_only:
                    door[i] = door.get(i, 0.0) + offered[i] * step
                elif p in self.holding and self.fleet[p] <= 0:
                    # Whoever has waited longer than the callers' patience is gone.
                    most = offered[i] * max(self.system.patience_s, step)
                    door[i] = min(door.get(i, 0.0) + offered[i] * step, most)
                else:
                    self.failed.add(i)
        return out

    def _hand_to_jobs(
        self, p: int, door: dict[int, float], offered: Sequence[float], out: list[float],
        step: float,
    ) -> None:  # fmt: skip
        """Let Jobs take messages; what they finish is the work of the step, the rest waits."""
        here, starter = self.signals.here[p], self.starters[p]
        amounts = {i: door.get(i, 0.0) + offered[i] * step for i in here}
        total = math.fsum(amounts.values())
        shares = {i: n / total if total > 0 else 1 / len(here) for i, n in amounts.items()}
        seconds = math.fsum(shares[i] * self.system.inside[i] for i in here) / 1000
        coming = math.fsum(offered[i] for i in here) * step
        done = starter.work(math.fsum(door.values()), coming, seconds, step)
        left = 1 - starter.taken / total if total > 0 else 1.0
        for i in here:
            out[i] = done * shares[i] / step
            door[i] = amounts[i] * left
        self.fleet[p] = starter.serving
        self.signals.inside[p] = starter.held

    def _down(self, now: float, pool: int, notices: float | None) -> bool:
        """Return whether callers have left a pool because no instance of it works.

        Args:
            now: The time.
            pool: The pool.
            notices: The seconds that takes, and coming back; by the health check of the pool's
                balancer when None.
        """
        dispatch = self.model.pools[pool].group.dispatch
        health = dispatch.health if dispatch is not None else None
        late = back = notices or 0.0
        if notices is None and health is not None:
            late, back = health.every * health.fails_after, health.every * health.joins_after
        return any(
            event.capacity <= 0
            and pool in event.pools
            and event.start + late <= now < event.end + back
            for event in self.happenings
        )

    def _try_elsewhere(self, base: Sequence[float], attempts: list[float]) -> None:
        """Let a new try of an action with several groups go to any of them, by its shares."""
        for members in self.parts:
            total = sum(base[i] for i in members)
            if len(members) > 1 and total > 0:
                shares = [base[i] / total for i in members]
                for i, rate in zip(members, self.trying.share_out(members, shares), strict=True):
                    attempts[i] = rate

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
        system, self.came = self.system, offered
        state = [
            step, system.warmth, *offered, *system.ready, *system.factor, *system.slower,
            *system.capacity, *system.kept, *system.blind, *system.credits, *system.level,
            *system.crowd, *system.inside,
        ]  # fmt: skip
        last = self.last
        whole = not any(system.older) and not any(system.parts)
        if last is not None and whole and _same(state, last[0]):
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
                    self.signals.owed[i] = offered[i] * step * system.crowd[p]

    def _share_out(
        self, p: int, ready: float, offered: Sequence[float], now: float, step: float
    ) -> None:
        """Change a pool's instances, and give each the share that its balancer gives it."""
        spreading = self.spread.get(p)
        if spreading is None:
            self._resize(p, ready)
            return
        gone = {
            e.zone for e in self.happenings if e.zone and p in e.pools
            and e.start <= now < e.end + self._admitted_late(p, e)
        }  # fmt: skip
        # With the instances of a zone gone, those of the others stay as many as they are.
        there = self.fleet[p] if gone else ready
        healed = {
            e.zone for e in self.happenings if e.zone in gone and p in e.pools
            and self._healed(p, e, now)
        }  # fmt: skip
        before, self.load[p] = self.load[p], self._arriving(p, offered)
        grown = self.load[p] / before if before > 0 else 1.0
        shares = spreading.step(now, step, there, grown, gone)
        if healed:  # as many as before, all in the other zones
            left = sum(share.count for share in shares)
            shares = [replace(s, count=s.count * self.fleet[p] / left) for s in shares]
        if len(shares) < 2 and not self.system.parts[p]:
            self._resize(p, ready)
            return
        pool = self.model.pools[p]
        fresh = {s: self._fresh(p, s) for s in pool.stations
                 if self.model.stations[s].burst is not None}  # fmt: skip
        self.system.split(p, shares, fresh)

    def _arriving(self, p: int, offered: Sequence[float]) -> float:
        """Return the events a second that a pool handles or works on."""
        return sum(offered[i] for i in self.works_on[p])

    def _cut_off(self, outcome: Outcome, step: float) -> None:
        """Fail the requests that take longer than an instance waits for them when it leaves.

        One that is gone at once waits for none. They came over a longer time than one step, and
        only those at the leaving instances fail. They have come before, so what the others take now
        that must do more says nothing of them.
        """
        means, variances = self.took or (outcome.mean, outcome.variance)
        self.took = list(outcome.mean), list(outcome.variance)
        going = [
            (p, left / (self.fleet[p] + left), self.leaving[p].drain)
            for p, left in self.left.items()
        ]
        for event in self.happenings:
            if event.capacity < 1 and self.at <= event.start < self.at + step:
                for p in event.pools:
                    given = self.model.pools[p].group.dispatch
                    health = given.health if given is not None else None
                    if health is not None and not health.retried:
                        going.append((p, share_of_gone(given, event.capacity, event.zone), 0.0))
        for p, part, drain in going:
            for i, action in enumerate(self.model.actions):
                if action.handler != p or not action.external:
                    continue
                seconds = longer_than(means[i] / 1000, variances[i] / 1e6, drain)
                if seconds > 0:
                    more, before = self.cut.get(i, (0.0, 0.0))
                    self.cut[i] = (more + part * seconds, max(part, before))
        for i, (seconds, part) in list(self.cut.items()):
            share = min(seconds / step, part)
            outcome.kept[i] *= 1 - share
            outcome.served[i] *= 1 - share
            self.cut[i] = (seconds - share * step, part)
            if self.cut[i][0] <= 1e-9 * step:
                del self.cut[i]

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

    def _healed(self, p: int, event: Happening, now: float) -> bool:
        """Return whether a group has other instances for those a zone took with it."""
        group = self.model.pools[p].group
        if not event.zone or group.heals is None or event.capacity <= 0:
            return False
        health = group.dispatch.health if group.dispatch is not None else None
        noticed = max(group.heals, health.notices if health is not None else 0.0)
        if group.heals > 0:
            self.model.facts.add("asg.notice_s")
        return now >= event.start + noticed + group.ready_after + _admitted(self.model.pools[p])

    def _admitted_late(self, p: int, event: Happening) -> float:
        """Return how long instances that are back get nothing, until they have passed checks.

        Those that were back before anybody noticed never stopped getting requests.
        """
        given = self.model.pools[p].group.dispatch
        health = given.health if given is not None else None
        if health is None or not 0 < event.capacity < 1:
            return 0.0
        return health.admits if event.end - event.start > health.notices else 0.0

    def _prepare(self, now: float, offered: Sequence[float], step: float) -> None:
        """Apply events, cache warmth and the capacity of serverless platforms."""
        system = self.system
        for p in range(len(self.model.pools)):
            system.factor[p] = system.slower[p] = 1.0
            system.blind[p] = 0.0
        for event in self.happenings:
            for p in event.pools:
                given = self.model.pools[p].group.dispatch
                late = self._admitted_late(p, event)
                if self._healed(p, event, now):
                    late = -math.inf
                    self.healed.setdefault((p, event), now)
                if event.start <= now < event.end + late:
                    system.factor[p] *= event.capacity
                    if self.fleet[p] * event.capacity >= 1:
                        found = blind(given, event.start, event.end, event.capacity, now, step,
                                      event.zone, self.fleet[p])  # fmt: skip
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
        if self.fleet[p] <= 0:  # it went to zero: what comes waits, or fails, where one would be
            self.system.speed[p] = self.system.factor[p] = 0.0
            self._resize(p, 1.0)
            return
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
        need = needed_containers(system, self.model, p, offered)
        here = [i for i, a in enumerate(self.model.actions) if a.handler == p]
        at_once = sum(offered[i] * system.at_rest[i] / 1000 for i in here)
        each, busy = 1000.0, 0.0
        if pool.cpu is not None:
            each = system.capacity[pool.cpu]
            busy = sum(offered[a] * u for a, u in self.model.stations[pool.cpu].work.items())
        before = system.ready[p]
        room = before + elastic.grow * step if elastic.grow is not None else math.inf
        wanted = min(max(math.ceil(need - 1e-9), elastic.low, 1.0), elastic.high, max(room, 1.0))
        recent = self.kept_warm.setdefault(p, deque())
        recent.append((now, wanted))
        keeps = elastic.keeps if elastic.keeps is not None else value_of("run.idle_s")
        while recent and recent[0][0] < now - keeps:
            recent.popleft()
        warm = max(w for _, w in recent)
        new = max(0.0, wanted - before)
        self.elastic_paid[p] = max(wanted, elastic.low)
        if pool.group.payer is not None:  # a plan pays for what runs, busy or not
            spare = elastic.spare if need > 0 else 0.0
            self.elastic_paid[p] = min(max(warm, elastic.low) + spare, elastic.high)
        asked, places = sum(offered[i] for i in here), pool.group.concurrency
        none_left = elastic.low <= 0 and self.quiet.get(p, 0.0) > keeps
        self.quiet[p] = self.quiet.get(p, 0.0) + step if asked <= 0 else 0.0
        if pool.group.payer is None and elastic.low <= 0 and self.quiet[p] > keeps:
            self.elastic_paid[p] = 0.0  # none is left until the next request
        if BY_REQUEST.match(pool.group.type):
            most = _most_at_once(at_once, asked, keeps)
            if none_left:  # all that come while the first ones start need a place
                most = max(most, at_once + asked * pool.group.cold_start_ms / 1000)
            there = min(math.ceil(most / (places or math.inf)), elastic.high)
            if none_left:
                recent[-1] = now, max(wanted, there)
            warm = max(warm, there)
        self._resize(p, warm)
        spread = system.ready[p] if places == 1 else wanted
        serving = serving_instances(
            spread, asked, max(at_once - busy / 1000, 0.0) / max(asked, 1e-9),
            busy / 1000 / max(asked, 1e-9), cpus=max(each / 1000, 1e-3), places=places,
            step=CLOUD_RUN_STEP_S,
        )  # fmt: skip
        self.serving[p] = serving, idle_instances(elastic.low, spread, serving)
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
        if elastic.pauses_after is not None:
            self.quiet[p] = self.quiet.get(p, 0.0) + step if busiest <= 0 else 0.0
            if self.quiet[p] > elastic.pauses_after:
                self.elastic_paid[p] = 0.0
        system.worker_use[p] = system.occupied[p] = (
            system.ready[p] * min(busiest, 1.0) / elastic.high
        )

    def _timeouts(self, outcome: Outcome) -> None:
        """Count requests that outlast their caller's patience as failed."""
        limit = self.system.patience_s * 1000
        for i, action in enumerate(self.model.actions):
            mean, variance = outcome.mean[i], outcome.variance[i]
            if not action.external or i in self.system.shed or variance <= 0:
                continue
            if mean + 8 * math.sqrt(variance) >= limit and any(self.system.behind):
                # The queue at old instances gets shorter while somebody waits there, so nearly
                # nobody outlasts it who would with a queue that stays. Its average alone counts.
                at = self._all_alike(self.system.met)
                mean, variance, *_ = moments(self.system.seen[i], i, self.model.stations, at)
            if mean + 8 * math.sqrt(variance) >= limit:
                outcome.kept[i] *= gamma_share(mean, variance, limit)

    def _all_alike(self, at: Conditions) -> Conditions:
        """Return the conditions with the average queue at old and new instances."""
        busy = [replace(one, apart=()) if one.apart else one for one in at.busy]
        views = {p: found for p, found in at.views.items() if self.system.parts[p]}
        return replace(at, busy=busy, views=views)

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
        for i, split in series.split.items():
            split.kept.append(outcome.kept[i])
            split.variance.append(outcome.variance[i])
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
        for p in range(len(self.model.pools)):
            scaler = self.scalers.get(p)
            series.ready[p].append(system.ready[p] if self.fleet[p] > 0 else 0.0)
            series.door_wobble[p].append(system.door_wobble[p])
            if scaler is not None:
                series.watched.setdefault(p, []).append(scaler.watch)
                series.stands.setdefault(p, []).append(scaler.stand)
            elif p in self.node_pools:
                nodes, n = self.node_pools[p]
                series.stands.setdefault(p, []).append(nodes.stand(n))
            if p in series.worker_use:
                series.worker_use[p].append(system.worker_use[p])
            if p in series.occupied:
                series.occupied[p].append(system.occupied[p])
            if p in series.cold:
                series.cold[p].append(system.cold[p][0])
            if p in series.serving:
                serving, idle = self.serving.get(p, (0.0, 0.0))
                series.serving[p].append(serving)
                series.idle[p].append(idle)
            if p in series.refused:
                series.refused[p].append(system.crowd[p])
            if p in series.kept:
                keeper = self.keepers.get(p)
                series.kept[p].append(keeper.paid if keeper is not None else system.kept[p])
                series.beyond_kept[p].append(system.beyond_kept[p])
            if p in series.age:
                waiting = self.signals.waiting(p)
                here = [i for i, a in enumerate(self.model.actions) if a.handler == p]
                rate = sum(outcome.served[i] for i in here)
                series.waiting[p].append(waiting)
                series.age[p].append(waiting / rate if rate > 0 else 0.0)
        for s, table in self.tables.items():
            series.units.setdefault(s, []).append(table.stand)
        for p, keeper in self.keepers.items():
            series.prepared.setdefault(p, []).append(keeper.stand)
        for name, machines in self.machines.items():
            series.machines.setdefault(name, []).append(machines.stand)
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
                rule, there = self.instant.get(s), system.capacity[s]
                if rule is not None:
                    there = min(max(system.used[s], rule.min), rule.max)
                series.capacity[s].append(there)

    def _figures(
        self, i: int, base: float, offered: float, kept: float, served: float, mean: float,
        spread: float,
    ) -> tuple[float, ...]:  # fmt: skip
        """Return an action's figures of one step, in the order of :attr:`Series.by_action`."""
        limit = self.system.patience_s * 1000
        if not self.model.actions[i].external:
            return base, offered, served, 0.0, mean, *self._levels(i, mean, spread)
        failing = max(1 - kept, 0.0) ** (self.retries + 1)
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
        busy = {leg.station: system.busy[leg.station] for leg in action.legs if leg.station >= 0}
        odd = any(one.pauses or one.wait_shape for one in busy.values())
        unlike = system.met.views.get(action.handler, ())
        behind = () if unlike else _where_queues_differ(busy, system.met)
        kinds = unlike or behind
        if not odd and not kinds:
            halves = halves_of(action, i, self.model.stations, system.met)
            return found if halves is None else halves.quantiles(mean, _LEVELS)
        # The more kinds of instances there are, the longer one distribution takes to work out.
        near = 5 if unlike else 10
        like = (i, round(near * math.log(mean)), round(near * math.log(spread)), *(
            round(near * share) for share, _ in behind
        ))  # fmt: skip
        off = self.shapes.get(like)
        if off is None and not odd:
            each = [(n, *moments(action, i, self.model.stations, one)[:2]) for n, one in kinds]
            real = mixed_quantiles(each, _LEVELS)
            whole_time = moments(action, i, self.model.stations, system.met)[:2]
            known = gamma_quantiles(*whole_time, _LEVELS)
            off = self.shapes[like] = [a / max(b, 1e-9) for a, b in zip(real, known, strict=True)]
        elif off is None:
            whole = distribution(action, i, self.model.stations, system.met)
            known = time_quantiles(whole.mean, whole.variance, _LEVELS)
            real = percentiles(whole, _LEVELS)
            off = self.shapes[like] = [a / max(b, 1e-9) for a, b in zip(real, known, strict=True)]
        return list(accumulate((a * b for a, b in zip(found, off, strict=True)), max))


def _where_queues_differ(
    busy: Mapping[int, Busy], at: Conditions
) -> tuple[tuple[float, Conditions], ...]:
    """Return the conditions at each kind of instance of the group whose queues are least alike."""
    longest = max(busy, key=lambda s: max((b.backlog_ms for _, b in busy[s].apart), default=0.0),
                  default=-1)  # fmt: skip
    if longest < 0 or not busy[longest].apart:
        return ()
    out = []
    for share, there in busy[longest].apart:
        every = list(at.busy)
        every[longest] = there
        out.append((share, replace(at, busy=every)))
    return tuple(out)


def _turns(before: Sequence[float], rows: Rows) -> bool:
    """Whether the load of a part is another one than before."""
    if not before:
        return False
    for row in rows:
        for a, b in zip(row, before, strict=True):
            if abs(a - b) > _TURNS * (a if a > b else b):
                return True
    return False


def _most_at_once(at_once: float, per_s: float, keeps: float) -> float:
    """Return the most requests to expect in progress while an idle instance is kept.

    A request that finds no room starts an instance, and random arrivals find ``n`` others in
    progress as often as Poisson's law says. There are enough once fewer than one of the requests
    of that time would find none.
    """
    if at_once <= 0 or per_s <= 0:
        return 0.0
    rare = -math.log(max(keeps * per_s, 2.0))

    def seldom(n: int) -> bool:
        share = n * math.log(at_once) - at_once - math.lgamma(n + 1)
        return share - math.log1p(-at_once / (n + 1)) < rare

    low = math.ceil(at_once)
    return low + bisect_left(range(low, low + 40 + 10 * math.isqrt(low)), True, key=seldom)


def _unlike(parts: Sequence[Part]) -> tuple[float, str]:
    """Return the load of the busiest instance over the average one, and why it has more."""
    count = sum(part.count for part in parts)
    if not parts or count <= 0:
        return 1.0, ""
    busiest = max(parts, key=lambda part: part.load / part.count)
    most = busiest.load / busiest.count * count
    if any(part.age for part in parts):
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
    clock: Clock = MONDAY,
    pace: Pace | None = None,
    others: Others | None = None,
    luck: float = 0.0,
    swinging: Collection[int] = (),
) -> Run:
    """Run ``model`` through ``curve``.

    Args:
        model: The model.
        curve: The multipliers of every action.
        per_action: Curves of actions that have their own, by position, with the same steps.
        happenings: Things that go wrong on the way.
        cold_cache: When a cache starts empty.
        clock: The date and time of its first second, which plans go by.
        pace: Takes down how long the steps are, for parts of the stack to be played by themselves.
        others: The rest of the stack, when the model is such a part.
        luck: How much later than on average scaling notices what happens, from -1 to 1
            (:class:`~stackweight.timeline.tracker.Tracker`).
        swinging: The pools that are at one of two counts by chance. They have the lower one from
            the start with bad ``luck``, and stay at the higher one with good.
    """
    curves = [(per_action or {}).get(i, curve) for i in range(len(model.actions))]
    step, count = curve.step_s, len(curve.values)
    turns = curve.repeats and (len(set(curve.values)) > 1 or _is_planned(model))
    before = (_LEARNS if _foresees(model) else 1) if turns else 0
    if others is not None:
        turns, before = others.rounds > 0, others.rounds
    if pace is not None:
        pace.rounds = before
    begin = -before * count * step if turns else -_SETTLE_S
    repeats = curve.duration_s if turns and curve.duration_s % 3600 < 1 else 0.0
    timing = _Timing(clock, begin, curve.duration_s, repeats, luck)
    run = _Simulation(model, curves, happenings, cold_cache, timing, pace, others)
    for p in swinging:
        run.scalers[p].lean()
    table = [list(row) for row in zip(*(c.values for c in curves), strict=True)] if curves else []
    if not table:
        table = [[] for _ in range(count)]
    rows = [rows_of(curves, n) for n in range(count)]
    _credits_at_rest(run, table if curve.repeats else table[:1])
    events, cold = run.happenings, run.cold_cache
    run.happenings, run.cold_cache = (), None
    if turns:
        n = -before * count
        while n < 0:
            joined = max(1, int(min(_ROUGH_S, -n * step - _CLOSE_S) / step + 1e-6))
            here = tuple(row for k in range(n, n + joined) for row in rows[k % count])
            run.play(n * step, joined * step, here, None)
            n += joined
    else:
        quiet = max(step, _SETTLE_S / _SETTLE_STEPS)
        steps = round(_SETTLE_S / quiet)
        for n in range(steps):
            run.advance((n - steps) * quiet, quiet, rows[0][0], None)
    run.happenings, run.cold_cache = events, cold
    series = Series.of(model)
    differ = {p: how for p, s in run.scalers.items() if (how := s.differs(0.0))}
    for scaler in [*run.scalers.values(), *run.keepers.values(), *run.tables.values()]:
        scaler.changes.clear()
        scaler.interrupted.clear()
    for nodes, i in run.node_pools.values():
        nodes.changes[i].clear()
    for machines in run.machines.values():
        machines.changes.clear()
    times = [n * step for n in range(count)]
    played: list[int] = []
    n = 0
    while n < count:
        joined = alike(rows, n, run.at_ease(times[n], step, rows[n]), run.fullest)
        if others is not None:
            joined = min(joined, others.most(times[n], n))
        if pace is not None:
            pace.begins.append(times[n])
            pace.steps.append(joined)
        here = rows[n] if joined == 1 else tuple(row for one in rows[n : n + joined] for row in one)
        run.play(times[n], joined * step, here, series)
        played.append(joined)
        n += joined
    if len(played) < count:
        spread_out(series, played, {int(at / step + 1e-6) for at in run.starts})
    for p in run.holding:
        _wait_for_the_first(series, p, run.signals.here[p], step)
    look_ahead(model, series, step)
    return Run(
        step,
        times,
        series,
        {p: s.changes for p, s in (*run.scalers.items(), *run.keepers.items())},
        {s: t.changes for s, t in run.tables.items()},
        {p: nodes.changes[i] for p, (nodes, i) in run.node_pools.items()},
        {p: s.interrupted for p, s in run.scalers.items() if s.interrupted},
        tuple(happenings),
        {name: machines.changes for name, machines in run.machines.items()},
        run.healed,
        differ=differ,
    )


def _wait_for_the_first(series: Series, p: int, here: Sequence[int], step: float) -> None:
    """Add the time until the first instance serves to the answers of requests that wait for it."""
    ready = series.ready[p]
    opens = len(ready)
    for n in range(len(ready) - 1, -1, -1):
        if ready[n] > 0:
            opens = n
            continue
        wait = (opens - n - 0.5) * step * 1000
        for i in here:
            for figures in (series.mean, series.p50, series.p95, series.p99):
                figures[i][n] = wait + (figures[i][opens] if opens < len(ready) else 0.0)


def _rules_of(model: LoadModel) -> list[Scaling]:
    kept = (k.scaling for k in _keepers(model).values())
    groups = (*(p.group.scaling for p in model.pools), *kept)
    return [r for r in (*groups, *(s.autoscale for s in model.stations)) if r is not None]


def _is_planned(model: LoadModel) -> bool:
    """Whether anything in the model goes by the clock."""
    return any(r.plans for r in _rules_of(model))


def _foresees(model: LoadModel) -> bool:
    return any(r.forecast is not None for r in _rules_of(model))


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
