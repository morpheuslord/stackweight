"""The small queueing model that a simulation steps through time.

The routed load and the stack are reduced to a few objects: a :class:`Pool` per group of
interchangeable resources, a :class:`Station` per limit of a pool (its CPU, its queries, its
bandwidth, a quota ...), and an :class:`ActionModel` per action with the work it puts on each
station and the :class:`Leg` s its response time is made of. :mod:`stackweight.timeline.build`
makes them; :mod:`stackweight.timeline.steady` and :mod:`stackweight.timeline.simulate` use
them.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Self

from stackweight.kubernetes.fitting import Fitter
from stackweight.load.parts import Part
from stackweight.timeline.infra import Burst, Group
from stackweight.timeline.names import base_of
from stackweight.timeline.queueing import Order
from stackweight.timeline.rules import Scaling
from stackweight.timeline.schema import ClientsDef, GoalsDef

__all__ = [
    "ActionModel",
    "Growth",
    "Leg",
    "LoadModel",
    "NodeModel",
    "Pool",
    "Station",
    "StationKind",
]

type StationKind = Literal["queue", "rate", "held"]


@dataclass(frozen=True, slots=True)
class Growth:
    """How a service on demand raises what it takes: a multiple of its highest load so far.

    Attributes:
        times: The multiple of the highest load it takes at once.
        after: Seconds until a new highest load counts.
        most: The most it ever takes.
    """

    times: float
    after: float
    most: float


@dataclass(slots=True)
class Station:
    """One limit of a pool.

    - ``queue``: work takes turns on ``servers`` servers and waits when they are busy;
    - ``rate``: a quota per second; what is over it is refused;
    - ``held``: something each request holds while it runs (memory, a connection, a port);
      what does not fit is refused.

    Attributes:
        pool: The pool's position.
        dimension: What is limited, a capacity dimension or a name such as ``row_lock``.
        kind: How it behaves.
        capacity: Units per second, or units held for ``held``: per instance when
            ``per_instance``, else in all.
        servers: Servers of one instance, for ``queue``.
        order: How a queue serves.
        per_instance: Whether every instance brings its own.
        burst: Its burst credits, per instance.
        start_credits: Share of the credits there at the start.
        unlimited: Going on without credits, for a charge.
        spread: Squared coefficient of variation of one piece of work.
        work: Units per event, by action position.
        visits: Times one event uses it, by action position.
        square: Sum over the visits of the squared units, by action position.
        unit: The unit of ``capacity``.
        label: What a person calls it.
        source: Where the capacity comes from: a benchmark entry, a fact or a setting.
        is_account_limit: The limit belongs to the account or region, not the resource.
        fact: The fact it rests on, when it is one.
        autoscale: How its capacity itself is changed (a table's provisioned throughput).
        grows: How its capacity follows the highest load, for a service on demand.
        towards: For a connection pool, the pool its connections go to.
    """

    pool: int
    dimension: str
    kind: StationKind
    capacity: float
    servers: int = 1
    order: Order = "in_order"
    per_instance: bool = True
    burst: Burst | None = None
    start_credits: float = 1.0
    unlimited: bool = False
    spread: float = 1.0
    work: dict[int, float] = field(default_factory=dict)
    visits: dict[int, float] = field(default_factory=dict)
    square: dict[int, float] = field(default_factory=dict)
    unit: str = ""
    label: str = ""
    source: str = ""
    is_account_limit: bool = False
    fact: str | None = None
    autoscale: Scaling | None = None
    towards: int = -1
    grows: Growth | None = None

    def add(self, action: int, units: float, visits: float) -> None:
        """Add work of ``units`` in all over ``visits`` visits per event."""
        if units <= 0:
            return
        self.work[action] = self.work.get(action, 0.0) + units
        self.visits[action] = self.visits.get(action, 0.0) + visits
        each = units / visits if visits > 0 else units
        self.square[action] = self.square.get(action, 0.0) + max(visits, 1e-12) * each * each

    def mixed(self, rates: Sequence[float]) -> tuple[float, float, float]:
        """Return the visits a second, the average work of one and its squared variation.

        Pieces of very different size on one station vary more than each kind does by
        itself, which makes everyone wait longer.
        """
        visits = work = square = 0.0
        for action, units in self.work.items():
            rate = rates[action]
            visits += rate * self.visits[action]
            work += rate * units
            square += rate * self.square[action]
        if visits <= 0 or work <= 0:
            return 0.0, 0.0, self.spread
        mean = work / visits
        return visits, mean, max(0.0, (1 + self.spread) * square / visits / (mean * mean) - 1)

    def kinds(self, rates: Sequence[float]) -> list[tuple[float, float, float]]:
        """Return the visits a second, the average work and its squared variation, by action."""
        out: list[tuple[float, float, float]] = []
        for action, units in self.work.items():
            visits = self.visits[action]
            if rates[action] > 0 and visits > 0 and units > 0:
                each = units / visits
                spread = (1 + self.spread) * self.square[action] / visits / (each * each) - 1
                out.append((rates[action] * visits, each, max(spread, 0.0)))
        return out


@dataclass(slots=True)
class Pool:
    """Interchangeable instances behind one address or one indexed group.

    Attributes:
        label: The address shown.
        members: The resources it stands for.
        group: How one of them works.
        instances: Instances in all at the start.
        workers: Requests one instance takes at once; None for no limit.
        stations: Positions of its stations.
        cpu: The position of its CPU station, if it has one.
        backlog_only: It only does work from queues, which waits instead of failing.
        queue_limit: Requests that may wait at one instance; None for as many as can still
            be answered in time.
        connections: Connection pools of each instance: the station of the pool and the
            most connections, by target pool.
        network: Bytes that one event of each action brings in and sends out, by the metric
            that counts them: a rule can follow it where the bandwidth is not known.
    """

    label: str
    members: tuple[str, ...]
    group: Group
    instances: float
    workers: float | None = None
    stations: list[int] = field(default_factory=list)
    cpu: int | None = None
    backlog_only: bool = False
    queue_limit: float | None = None
    connections: dict[int, int] = field(default_factory=dict)
    network: dict[str, dict[int, float]] = field(default_factory=dict)

    @property
    def address(self) -> str:
        """The address it goes by in the data: its own, or its first member's.

        The label of servers that are written one by one is for people and is no address.
        """
        bases = {base_of(m) for m in self.members}
        return self.members[0] if len(bases) > 1 else self.label

    @property
    def several(self) -> list[str]:
        """The resources it stands for, when it is more than one."""
        return list(self.members) if len(self.members) > 1 else []


@dataclass(slots=True)
class Leg:
    """One part of a request's response time.

    Attributes:
        name: What it is, for the breakdown.
        base_ms: Time it takes when nothing else is running.
        spread: Squared coefficient of variation of that time.
        station: The station it may wait at, or -1.
        visits: Times it waits there.
        share: The part of requests that take it.
        beside: The position of the leg it runs alongside with, or -1.
        pool: The pool that answers, whose slowness an event can change, or -1.
        connections: The connection-pool station it holds meanwhile, or -1.
        is_cpu: It is CPU time at the handler.
        in_path: It happens before the request reaches the handler.
        awaits: The action it waits for, or -1; ``visits`` is how many runs of it, one after the
            other, and ``base_ms`` what they take when nothing queues.
        on_miss: Only requests that miss a cache take it, so ``share`` is the usual miss ratio.
    """

    name: str
    base_ms: float
    spread: float = 0.0
    station: int = -1
    visits: float = 1.0
    share: float = 1.0
    beside: int = -1
    pool: int = -1
    connections: int = -1
    is_cpu: bool = False
    in_path: bool = False
    on_miss: bool = False
    awaits: int = -1


@dataclass(slots=True)
class ActionModel:
    """One action.

    Attributes:
        name: Its name.
        rate: Events per second at average load.
        external: Clients wait for it; False for work from a queue or a schedule.
        handler: The pool that handles it, or -1.
        legs: The parts of its response time, in order.
        timed: Whether the definition says how long it waits for other services; without it
            the time is only CPU work and queueing.
        queues: Addresses of the queues it takes its work from.
        feeds: Addresses of the queues it puts messages on.
        together: How many of its events come at the same moment, because one event of another
            action sets them all off.
        part: What it is of an action whose requests go to several groups.
    """

    name: str
    rate: float
    external: bool
    handler: int = -1
    legs: list[Leg] = field(default_factory=list)
    timed: bool = True
    queues: frozenset[str] = frozenset()
    feeds: frozenset[str] = frozenset()
    together: float = 1.0
    part: Part | None = None

    @property
    def label(self) -> str:
        """The action as people know it."""
        return self.part.action if self.part is not None else self.name

    @property
    def is_copy(self) -> bool:
        """Whether nobody waits for its answers, since its requests are copies of others."""
        return self.part is not None and self.part.mirror

    @property
    def is_aside(self) -> bool:
        """Whether its times are not those of the action: a copy, or nobody known answers."""
        return self.is_copy or (self.part is not None and bool(self.part.missing))


@dataclass(frozen=True, slots=True)
class NodeModel:
    """The nodes of a Kubernetes cluster, which its workloads share.

    Attributes:
        fitter: Packs pods onto nodes.
        number: The cluster's position in ``fitter``.
        first: The position of its first node pool among the model's pools.
        count: How many node pools it has.
        pods: Pods by workload at average load.
        workloads: The workloads the simulation follows, with the position of their pool.
    """

    fitter: Fitter
    number: int
    first: int
    count: int
    pods: Mapping[str, int]
    workloads: Mapping[str, int]

    def __deepcopy__(self, memo: dict[int, Any]) -> Self:
        """Return the same object: it never changes, and the fitter holds the whole stack."""
        return self


@dataclass(slots=True)
class LoadModel:
    """Everything a simulation needs.

    Attributes:
        pools: The pools, callers before what they call.
        stations: The stations, grouped by pool in the same order.
        actions: The actions.
        clients: How callers behave.
        goals: What the application promises.
        cold_work: With an empty cache: work per event by station and action, where it
            differs from the usual.
        connection_limits: Connections a database accepts, by pool, where it is known.
        facts: Ids of the facts used.
        gaps: What cannot be assessed, and why.
        nodes: The nodes of the clusters whose workloads are among the pools.
    """

    pools: list[Pool]
    stations: list[Station]
    actions: list[ActionModel]
    clients: ClientsDef
    goals: GoalsDef
    cold_work: dict[tuple[int, int], float] = field(default_factory=dict)
    connection_limits: dict[int, float] = field(default_factory=dict)
    facts: set[str] = field(default_factory=set)
    gaps: list[tuple[str, str, str]] = field(default_factory=list)
    nodes: list[NodeModel] = field(default_factory=list)

    def rate_at(self, pool: int) -> float:
        """Return the events a second that a pool handles at the average load."""
        return sum(action.rate for action in self.actions if action.handler == pool)
