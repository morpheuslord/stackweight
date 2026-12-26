"""Reduce a routed load and its stack to the model a simulation steps through.

The router already says how much of each operation every action puts on every resource. Here
that becomes work per event at each limit, and the limits themselves get their capacity: from
the definition, the benchmark library, the machine's published size, or a documented quota. A
limit with no known capacity is not guessed; it is listed in the model's ``gaps``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Final

from stackweight.benchmarks.model import CapacityFigure
from stackweight.benchmarks.source import BenchmarkSource
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.expand import RequestPlan
from stackweight.load.operations import Operation
from stackweight.load.routing import RoutingResult
from stackweight.load.targets_schema import Target
from stackweight.pricing.source import PriceSource
from stackweight.timeline.facts import value_of
from stackweight.timeline.limits import Limits
from stackweight.timeline.links import LoadGraph
from stackweight.timeline.listed import note_listed
from stackweight.timeline.model import ActionModel, Leg, LoadModel, Station
from stackweight.timeline.names import base_of

__all__ = ["build_model"]

_QUEUE_TYPES: Final = re.compile(
    r"sqs_queue|servicebus_queue|servicebus_subscription|storage_queue|pubsub|kinesis_stream"
    r"|eventhub|cloudflare_queue|mq_broker|msk_cluster"
)
_NAT_TYPES: Final = ("aws_nat_gateway",)
_QUERY_DIMENSIONS: Final = (
    "db_read_per_s",
    "db_write_per_s",
    "cache_read_per_s",
    "cache_write_per_s",
)


class _Builder(Limits):
    # Actions ---------------------------------------------------------------------------------

    def make_actions(
        self, handled: Mapping[str, list[str]], routes: Mapping[str, list[str]]
    ) -> list[ActionModel]:
        self._connection_pools()
        out: list[ActionModel] = []
        for i, name in enumerate(self.names):
            doc = self.defs.doc.actions[name]
            action = ActionModel(name, self.rates[name], doc.runs_on is None)
            action.together = self._together(name)
            action.part = self.defs.parts.get(name)
            action.handler = self.first_pool(handled[name])
            messages = frozenset(
                a
                for (a, op), by in self.routed.op_rates.items()
                if op == Operation.QUEUE_MESSAGE
                and name in by
                and _QUEUE_TYPES.search(self.graph.resources[a].type)
            )
            if action.external:
                action.feeds = messages
            else:
                action.queues = messages
            path = [a for a in routes.get(name, []) if a not in handled[name]]
            self._path_legs(action, i, path)
            plan = self.defs.plans.get(name)
            if plan is not None:
                self._plan_legs(action, i, plan)
            else:
                self._operation_legs(action, i)
            out.append(action)
        somebody_waits = {leg.awaits for a in out for leg in a.legs}
        for index, pool in enumerate(self.pools):
            here = [i for i, a in enumerate(out) if a.handler == index]
            pool.backlog_only = bool(here) and not any(
                out[i].external or i in somebody_waits for i in here
            )
        self._outbound(out)
        return out

    def _together(self, name: str) -> float:
        """Return how many events of an action come at the same moment, on average.

        One event of another action hands over all of its pieces of work at once. Of the events
        that come with ``n`` others there are ``n`` times as many as of such moments, so the
        average is that of all events and not of the moments.
        """
        came = others = 0.0
        for h in self.defs.handoffs:
            if h.target == name and h.source in self.rates:
                # Whoever waits for them asks for one after the other.
                each = 1.0 if h.wait else max(h.times / h.batch, 1.0)
                rate = self.rates[h.source] * h.share * h.times / h.batch
                came += rate
                others += rate * each
        alone = max(self.rates[name] - came, 0.0)
        return (others + alone) / (came + alone) if came > 0 else 1.0

    def _waits(self, pool: int, action: int, *, skip_cpu: bool) -> Iterable[tuple[int, Station]]:
        """Yield the stations of ``pool`` where the action's requests take turns."""
        for index in self.pools[pool].stations if pool >= 0 else ():
            station = self.stations[index]
            if station.kind != "queue" or action not in station.work:
                continue
            if skip_cpu and index == self.pools[pool].cpu:
                continue
            yield index, station

    def _path_legs(self, action: ActionModel, i: int, path: list[str]) -> None:
        for pool in dict.fromkeys(self.pool_of[a] for a in path if a in self.pool_of):
            for index, station in self._waits(pool, i, skip_cpu=False):
                label = f"{self.pools[pool].label}: {station.label}"
                visits = station.visits[i]
                action.legs.append(Leg(label, 0.0, station=index, visits=visits, in_path=True))

    def _cpu_leg(
        self,
        action: ActionModel,
        i: int,
        base_ms: float,
        visits: float,
        share: float = 1.0,
        name: str = "CPU work",
    ) -> None:
        pool = action.handler
        station = self.pools[pool].cpu if pool >= 0 else None
        spread = self.spread_of(self.pools[pool]) if pool >= 0 else self.service_scv
        index = station if station is not None and i in self.stations[station].work else -1
        action.legs.append(
            Leg(name, base_ms, spread / max(visits, 1.0), index, visits, share, is_cpu=True)
        )

    def _plan_legs(self, action: ActionModel, i: int, plan: RequestPlan) -> None:
        steps = self.defs.doc.actions[action.name].request
        doc_steps = steps.steps if steps is not None else []
        first = len(action.legs)
        previous = -1
        seen: set[int] = set()
        for n, step in enumerate(plan.steps):
            begun = len(action.legs)
            at_handler = step.target == plan.at
            if step.do == "compute" and at_handler:
                self._cpu_leg(
                    action,
                    i,
                    step.time_ms,
                    max(step.times, 1e-9),
                    step.share,
                    step.label or "CPU work",
                )
                main = len(action.legs) - 1
            else:
                pool = self.first_pool(self.matched(step.target))
                waiting = [
                    (s, st)
                    for s, st in self._waits(pool, i, skip_cpu=False)
                    if st.dimension != "network_bps"
                ]
                name = step.label or f"{step.do.replace('_', ' ')}: {self._name(step.target, pool)}"
                works = step.do == "compute" and pool >= 0
                spread = self.spread_of(self.pools[pool]) if works else self.wait_scv
                leg = Leg(
                    name,
                    step.time_ms,
                    spread / max(step.times, 1.0),
                    visits=step.times,
                    share=step.share,
                    pool=pool,
                )
                if waiting:
                    leg.station = waiting[0][0]
                    seen.update(s for s, _ in waiting)
                self._hold_connection(action, leg, pool)
                action.legs.append(leg)
                main = len(action.legs) - 1
                for index, _ in waiting[1:]:
                    action.legs.append(
                        Leg(
                            f"{name} ({self.stations[index].label})",
                            0.0,
                            station=index,
                            visits=step.times,
                            share=step.share,
                        )
                    )
            if n < len(doc_steps) and doc_steps[n].on_miss:
                for leg in action.legs[begun:]:
                    leg.on_miss = leg.share < 1  # the wait for a connection too
            if n and n < len(doc_steps) and doc_steps[n].alongside and previous >= first:
                action.legs[main].beside = previous
            previous = main
        for awaited in plan.awaits:
            action.legs.append(
                Leg(
                    f"waiting for {awaited.action}",
                    awaited.ms,
                    self.wait_scv,
                    visits=awaited.times,
                    share=awaited.share,
                    awaits=self.names.index(awaited.action) if awaited.action in self.names else -1,
                )
            )
        for pool, holder in enumerate(self.pools):
            if pool == action.handler:
                for index, station in self._waits(pool, i, skip_cpu=True):
                    if index not in seen and station.dimension != "pool_connections":
                        label = f"{holder.label}: {station.label}"
                        action.legs.append(Leg(label, 0.0, station=index))

    def _name(self, target: Target, pool: int) -> str:
        if pool >= 0:
            return self.pools[pool].label
        return target if isinstance(target, str) else target.type

    def _connection(self, handler: int, pool: int) -> int:
        if handler < 0 or pool < 0 or pool not in self.pools[handler].connections:
            return -1
        for index in self.pools[handler].stations:
            station = self.stations[index]
            if station.dimension == "pool_connections" and station.towards == pool:
                return index
        return -1

    def _hold_connection(self, action: ActionModel, leg: Leg, pool: int) -> None:
        """Make ``leg`` hold a connection, and wait for one the first time."""
        index = self._connection(action.handler, pool)
        if index < 0:
            return
        leg.connections = index
        waiting = next((e for e in action.legs if e.station == index), None)
        if waiting is None:
            label = self.stations[index].label
            action.legs.append(Leg(f"waiting for a {label}", 0.0, station=index, share=leg.share))
        else:
            waiting.share = max(waiting.share, leg.share)

    def _operation_legs(self, action: ActionModel, i: int) -> None:
        """Build the legs of an action given as a list of operations.

        ``latency_ms`` is the whole time at rest: the CPU time is taken out of it, and the
        rest is waiting for other services. Queueing is added on top wherever it happens.
        """
        latency = self.defs.latency_ms.get(action.name)
        in_path = {leg.station for leg in action.legs}
        cpu_ms = 0.0
        amount = self.defs.amounts.get(action.name, {}).get(Operation.CPU_MS, 0.0)
        cpu_pools = [
            p for p, pool in enumerate(self.pools) if self.calls(pool, (Operation.CPU_MS,)).get(i)
        ]
        if amount > 0 and cpu_pools:
            if action.handler not in cpu_pools:
                action.handler = cpu_pools[0] if action.handler < 0 else action.handler
            cpu_ms = self.calls(self.pools[cpu_pools[0]], (Operation.CPU_MS,)).get(i, 0.0)
            if action.handler in cpu_pools:
                cpu_ms = self.calls(self.pools[action.handler], (Operation.CPU_MS,)).get(i, 0.0)
                self._cpu_leg(action, i, cpu_ms, 1.0)
        rest = (latency or 0.0) - cpu_ms
        connection = -1
        if action.handler >= 0:
            connections = [
                self._connection(action.handler, p) for p in self.pools[action.handler].connections
            ]
            connection = next((c for c in connections if c >= 0), -1)
        if rest > 0:
            leg = Leg("waiting for other services", rest, self.wait_scv)
            if connection >= 0:
                self._hold_connection(action, leg, self.stations[connection].towards)
            action.legs.append(leg)
        action.timed = latency is not None
        for pool, holder in enumerate(self.pools):
            for index, station in self._waits(pool, i, skip_cpu=pool == action.handler):
                if index in in_path or station.dimension == "pool_connections":
                    continue
                label = f"{holder.label}: {station.label}"
                own = Leg(label, 0.0, station=index, visits=station.visits[i], pool=pool)
                if pool != action.handler:
                    self._hold_connection(action, own, pool)
                action.legs.append(own)

    def _connection_pools(self) -> None:
        """Add a station for each connection pool the definition gives a group."""
        for index, pool in enumerate(list(self.pools)):
            for entry in self.runtime.get(pool.members[0], ()):
                for given in entry.connections:
                    target = self.first_pool(self.matched(given.to))
                    if target < 0 or target == index or target in pool.connections:
                        continue
                    pool.connections[target] = given.per_instance
                    station = Station(
                        index,
                        "pool_connections",
                        "queue",
                        given.per_instance * 1000.0,
                        given.per_instance,
                    )
                    station.label = f"connection pool to {self.pools[target].label}"
                    station.source, station.unit = "runtime setting", "ms/s"
                    station.towards = target
                    self.add_station(station)
                    accepts = self.figure(
                        self.graph.resources[self.pools[target].members[0]], "connections"
                    )
                    if isinstance(accepts, CapacityFigure):
                        members = len(self.pools[target].members)
                        self.connection_limits[target] = accepts.value * members

    def _outbound(self, actions: list[ActionModel]) -> None:
        """Add the ports a NAT gateway or a hosting plan has for each outside address."""
        gateways: Mapping[str, list[str]] = getattr(self.graph, "gateways", {})
        for i, action in enumerate(actions):
            plan = self.defs.plans.get(action.name)
            if plan is None or action.handler < 0:
                continue
            handler = self.pools[action.handler]
            here = self.graph.resources[handler.members[0]]
            for step in plan.steps:
                targets = self.matched(step.target)
                if step.do == "compute" or not targets:
                    continue
                if self.graph.resources[targets[0]].provider == here.provider:
                    continue
                reuse = all(e.reuse_connections for e in self.runtime.get(here.address, ()))
                held = step.time_ms / 1000 * step.share
                if here.type.startswith(
                    ("azurerm_linux_web_app", "azurerm_windows_web_app", "azurerm_service_plan")
                ):
                    kept = held
                    if not reuse:
                        kept += value_of("appservice.snat_reclaim_s") * step.share * step.times
                    self._ports(action.handler, i, targets[0], kept, "appservice.snat_ports", True)
                for gateway in gateways.get(here.address, []):
                    if self.graph.resources[gateway].type in _NAT_TYPES:
                        if gateway not in self.pool_of:
                            self._add_pool(base_of(gateway), [gateway])
                        share = held / len(gateways[here.address])
                        fact_id = "nat.connections_per_destination"
                        self._ports(self.pool_of[gateway], i, targets[0], share, fact_id, False)

    def _ports(
        self, pool: int, action: int, target: str, held: float, fact_id: str, per_instance: bool
    ) -> None:
        dimension = f"ports to {target}"
        for index in self.pools[pool].stations:
            if self.stations[index].dimension == dimension:
                self.stations[index].add(action, held, 1.0)
                return
        station = Station(pool, dimension, "held", value_of(fact_id), fact=fact_id)
        station.label, station.unit = dimension, "connections"
        station.per_instance, station.source = per_instance, fact_id
        station.add(action, held, 1.0)
        self.add_station(station)

    def cold(self, routed: RoutingResult) -> dict[tuple[int, int], float]:
        """Return the work per event with an empty cache, where it is more than usual."""
        out: dict[tuple[int, int], float] = {}
        for index, station in enumerate(self.stations):
            pool = self.pools[station.pool]
            if station.dimension in ("row_lock", "pool_connections"):
                continue
            names = _QUERY_DIMENSIONS if station.dimension == "queries" else (station.dimension,)
            usual: dict[int, float] = {}
            colder: dict[int, float] = {}
            for name in names:
                for i, units in self.per_event(pool, name).items():
                    usual[i] = usual.get(i, 0.0) + units
                for i, units in self.per_event(pool, name, routed).items():
                    colder[i] = colder.get(i, 0.0) + units
            for i, units in colder.items():
                before = usual.get(i, 0.0)
                if units > before * 1.0001 and before > 0 and i in station.work:
                    out[(index, i)] = station.work[i] * units / before
        return out


def build_model(
    graph: LoadGraph,
    defs: CompiledDefinitions,
    routed: RoutingResult,
    rates: Mapping[str, float],
    benchmarks: BenchmarkSource,
    prices: PriceSource,
    *,
    cold: RoutingResult | None = None,
    stored: Mapping[str, float] | None = None,
) -> LoadModel:
    """Build the model of one scenario's load.

    Args:
        graph: The stack graph after the scenario is applied.
        defs: The compiled definitions.
        routed: Where the operations go at ``rates``.
        rates: Events per second of each action at average load.
        benchmarks: Where capacities come from.
        prices: Where published machine sizes come from.
        cold: The same routing with empty caches, when the profile empties one.
        stored: Bytes each address stores, for file systems whose speed depends on it.

    Returns:
        The model; actions with no events are left out.
    """
    builder = _Builder(graph, defs, routed, rates, benchmarks, prices, stored or {})
    routes = builder.routes()
    handled = builder.make_pools(routes)
    builder.make_stations()
    actions = builder.make_actions(handled, routes)
    builder.gaps.extend(note_listed(builder.links, builder.pools, builder.pool_of))
    if defs.doc.clients.arrivals is None:
        builder.facts.add("app.arrival_cv")
    if defs.doc.clients.timeout is None:
        builder.facts.add("client.timeout_s")
    return LoadModel(
        pools=builder.pools,
        stations=builder.stations,
        actions=actions,
        clients=defs.doc.clients,
        goals=defs.doc.goals,
        cold_work=builder.cold(cold) if cold is not None else {},
        connection_limits=builder.connection_limits,
        facts=builder.facts,
        gaps=sorted(set(builder.gaps)),
    )
