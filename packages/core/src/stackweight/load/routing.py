"""Routing operations to resources (design section 10.2).

Each action's operations are multiplied by the action's rate and walked along the relations
for that operation (:mod:`stackweight.load.walk`). Every relation for an operation receives
the operation's full rate. The result is demand per resource per dimension, the data flows
the estimate engine prices (NAT processing, cross-zone transfer, internet egress), data-flow
edges for the diagram, and the demand nobody serves.

Which relations take an action's units: for one operation, an action that a relation names
in ``actions`` uses only the relations that name it; every other action uses the relations
without ``actions``.

Where a relation's units start:

- every operation of an action with ``runs_on`` starts at those resources, divided evenly
  (work done inside the stack, such as a queue consumer);
- ``api_request`` and actions without API requests start outside the stack (``internet``);
- other operations of an action that makes API requests start at the resources that handle
  those requests (the last hop of the ``api_request`` relations that take the action),
  unless the relation's first hop is on the API request route before them (``bytes_in`` to
  the load balancer). Work whose first hop is those resources themselves (``cpu_ms`` on the
  API servers) stays on each of them.

Dimensions: rate operations give ``<op>_per_s``; ``bytes_in`` and ``bytes_out`` give
``network_bps`` on every resource that handles them and on every ``via`` resource;
``memory_mb`` and ``db_connection`` give a concurrency (rate x ``latency_ms``, Little's law);
``bytes_stored`` gives ``storage_bytes`` as growth per month. Peak demand is average demand
times the peak factor, except storage growth, which is a monthly figure.

Flows: byte operations move along each hop (``bytes_out`` in the reverse direction, towards
the source); an operation with ``bytes_each`` moves those bytes through its ``via``. A
relation with only ``via`` sends its bytes from the source to ``internet`` through the via
resource (``bytes_in`` comes the other way). Whenever a relation has a ``via`` (with or
without ``to``) and the source and the via resource are not known to share a zone, a second
flow from the source to the via resource carries the same bytes, so cross-zone transfer to
the gateway is priced: an instance in zone b reaching S3 through a NAT gateway in zone a pays
for the leg to the gateway. ``bytes_stored`` makes no flow.

Traffic from a private subnet to another platform (a hosted database, an outside API) leaves
through the subnet's NAT gateway without the relation saying so. A step of a request moves
what it sends and what it receives as two flows, one each way.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from math import ceil
from typing import Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_serializer

from stackweight.estimate.model import Flow
from stackweight.graph.ways import ANY_SERVICE, WayOut, outside_service
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.keys import PairDict, text_keys
from stackweight.load.operations import (
    CONCURRENCY_OPERATIONS,
    DEFAULT_BYTES_EACH,
    DIMENSION_UNITS,
    Dimension,
    Operation,
    amount_kind,
    dimension_of,
)
from stackweight.load.parts import owner_of
from stackweight.load.schema import Diagnostic, RelationDef
from stackweight.load.targets import target_key
from stackweight.load.trace import TraceStore
from stackweight.load.walk import (
    EXTERNAL,
    Pair,
    Reason,
    TargetResolver,
    Walk,
    walk_relation,
)
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.timeline.names import base_of
from stackweight.units import SECONDS_PER_MONTH

__all__ = ["DemandFigure", "Hop", "Router", "RoutingGraph", "RoutingResult", "Unserved"]

_FLOW_BYTE_OPS: Final = frozenset({Operation.BYTES_IN, Operation.BYTES_OUT, Operation.LOG_BYTES})
_NETWORK_OPS: Final = frozenset({Operation.BYTES_IN, Operation.BYTES_OUT})
_READ_OPS: Final = frozenset({Operation.DB_READ, Operation.CACHE_READ, Operation.OBJECT_GET})
_TIMED_OPS: Final = frozenset({Operation.FUNCTION_INVOCATION, Operation.API_REQUEST})
_READ_UNIT_BYTES: Final = 4096
_WRITE_UNIT_BYTES: Final = 1024
_READ_UNITS: Final = {None: 0.5, "eventual": 0.5, "strong": 1.0, "transactional": 2.0}
_WRITE_UNITS: Final = {None: 1.0, "transactional": 2.0}
_MAX_TERMS: Final = 8


class RoutingGraph(Protocol):
    """What routing needs from a graph. ``StackGraph`` satisfies it."""

    @property
    def resources(self) -> Mapping[str, Resource]:
        """Resources by address."""
        ...

    def zone_of(self, address: str) -> str | None:
        """Return the single known zone of ``address``, or None."""
        ...


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class DemandFigure(_Model):
    """Demand on one resource and dimension.

    Attributes:
        per_s_avg: Demand at average load, in the dimension's unit (``DIMENSION_UNITS``).
        per_s_peak: Demand at peak load.
        trace_id: The trace node of the average figure.
        by_action: Each action's share of the average figure.
    """

    per_s_avg: float = Field(ge=0)
    per_s_peak: float = Field(ge=0)
    trace_id: str
    by_action: dict[str, float]


class Unserved(_Model):
    """Demand that no resource serves.

    Attributes:
        operation: The operation.
        relation_index: The relation's position in ``relations``.
        action: The action causing it.
        per_s_avg: The demand lost, in the operation's unit, at average load.
        reason: ``target_excluded`` when the target is switched off in the scenario,
            ``no_match`` when the target matches no resource.
        target: The target that could not take it.
        path: Where the relation is in the definition.
    """

    operation: str
    relation_index: int
    action: str
    per_s_avg: float = Field(ge=0)
    reason: Literal["target_excluded", "no_match"]
    target: str
    path: str | None = None


class Hop(_Model):
    """Traffic moving from one end to another along the relations, summed over relations.

    ``source`` is ``internet`` where a relation's units start outside the stack; ``target``
    is ``internet`` where a relation with only ``via`` sends them out through the via
    resource. A ``via`` resource is a hop of its own (source to via, then via onwards).

    Attributes:
        source: Where the units come from: an address or ``internet``.
        target: Where they go: an address or ``internet``.
        operation: The operation.
        unit: The operation's unit: ``ops/s``, ``B/s`` or ``ms/s`` for rates, ``MB`` or
            ``connections`` for concurrency operations.
        per_s_avg: The amount moving along the hop at average load, in ``unit``.
        by_action: Each action's share of ``per_s_avg``.
    """

    source: str
    target: str
    operation: str
    unit: str
    per_s_avg: float = Field(ge=0)
    by_action: dict[str, float]


class RoutingResult(_Model):
    """Where every operation went.

    Attributes:
        demand: Demand per ``(address, dimension)``.
        op_rates: Average rate per ``(address, operation)`` and action, for operations the
            resource handles as a target (not as a ``via``); byte operations in bytes per
            second, ``*_ms`` operations in milliseconds per second.
        flows: Data flows for the estimate engine, in bytes per average month.
        call_bytes: Bytes per second at average load that counted calls (``db_write``,
            ``cache_read`` ...) move at each resource that handles them, per
            ``(address, op)``, from each relation's ``bytes_each`` or the default size; the
            estimate reads a database's written bytes as its changed data for backups.
        call_ms: Milliseconds of work per second at average load that ``function_invocation``
            and ``api_request`` calls take at each resource that handles them, per
            ``(address, op)``: each action's rate times its ``latency_ms``, rounded up to
            whole milliseconds per call as serverless platforms bill them.
        busy_ms: Each action's part of ``call_ms``.
        request_units: Request units per second at average load per ``(address, op)`` for
            ``db_read`` and ``db_write``, counted the way DynamoDB counts them from each
            relation's item size (``bytes_each`` or the default) and ``consistency``.
        unserved: Demand nobody serves.
        edges: ``data_flow`` edges between resources; ``attribute`` names the operation.
        hops: The amount each relation moves from one end to the next, by operation and
            action, including where it enters from and leaves to ``internet``; the diagram's
            load flow draws these.
        flow_bytes: Bytes per second at average load each action moves, per ``(source,
            target)`` of the data flows; what a flow costs is divided among actions by it.
        diagnostics: Warnings found while routing.
        peak_factor: The peak factor used.
        steady: Actions that are no busier at the peak.
    """

    demand: PairDict[DemandFigure]
    op_rates: PairDict[dict[str, float]]
    flows: list[Flow]
    unserved: list[Unserved]
    edges: list[Edge]
    request_units: PairDict[float] = {}
    call_bytes: PairDict[float] = {}
    call_ms: PairDict[float] = {}
    busy_ms: PairDict[dict[str, float]] = {}
    hops: list[Hop] = []
    flow_bytes: PairDict[dict[str, float]] = {}
    diagnostics: list[Diagnostic] = []
    peak_factor: float = 1.0
    steady: list[str] = []

    def peak_of(self, action: str) -> float:
        """Return the load of an action at the peak as a multiple of its average."""
        calm = any(action in (name, owner_of(name)) for name in self.steady)
        return 1.0 if calm else self.peak_factor

    @field_serializer(
        "demand", "op_rates", "request_units", "call_bytes", "call_ms", "busy_ms", "flow_bytes"
    )
    def _text_keys(self, value: Mapping[tuple[str, str], object]) -> dict[str, object]:
        return text_keys(value)


_ENDPOINTS: Final = ("aws_vpc_endpoint", "azurerm_private_endpoint")

type _FlowKey = tuple[str, str, str | None, bool]


def _flow_order(item: tuple[_FlowKey, float]) -> tuple[str, str, str, bool]:
    (source, target, via, assumed), _ = item
    return source, target, via or "", assumed


def _request_units(op: str, size: float | None, relation: RelationDef) -> float:
    """Return the request units one ``db_read`` or ``db_write`` counts, or 0 for other ops.

    DynamoDB rounds each item up to whole 4 KB (reads) or 1 KB (writes) units.
    """
    if size is None or op not in (Operation.DB_READ, Operation.DB_WRITE):
        return 0.0
    if op == Operation.DB_READ:
        return max(1, ceil(size / _READ_UNIT_BYTES)) * _READ_UNITS[relation.consistency]
    return max(1, ceil(size / _WRITE_UNIT_BYTES)) * _WRITE_UNITS.get(relation.consistency, 1.0)


def _op_unit(op: str) -> str:
    if op == Operation.MEMORY_MB:
        return "MB"
    if op == Operation.DB_CONNECTION:
        return "connections"
    return {"count": "ops/s", "bytes": "B/s", "ms": "ms/s"}[amount_kind(op)]


def _dimension_unit(dimension: str) -> str:
    return DIMENSION_UNITS[Dimension(dimension)] if dimension in Dimension else "ops/s"


class _Routing:
    """Accumulates one routing run."""

    def __init__(
        self,
        defs: CompiledDefinitions,
        resolver: TargetResolver,
        graph: RoutingGraph,
    ) -> None:
        self.defs = defs
        self.gateways: Mapping[str, Sequence[str]] = getattr(graph, "gateways", {})
        self.ways: Mapping[str, WayOut] = getattr(graph, "ways", {})
        self.resources = graph.resources
        self.region_of: Callable[[str], str | None] = getattr(graph, "region_of", lambda _: None)
        self.resolver = resolver
        self.contrib: dict[tuple[str, str], dict[tuple[str, str, str], tuple[float, float]]] = {}
        self.op_rates: dict[tuple[str, str], dict[str, float]] = {}
        self.flows: dict[_FlowKey, float] = {}
        self.flow_bytes: dict[tuple[str, str], dict[str, float]] = {}
        self.action = ""  # the one being routed, which every flow found belongs to
        self.request_units: dict[tuple[str, str], float] = {}
        self.call_bytes: dict[tuple[str, str], float] = {}
        self.call_ms: dict[tuple[str, str], float] = {}
        self.busy_ms: dict[tuple[str, str], dict[str, float]] = {}
        self.edges: set[tuple[str, str, str]] = set()
        self.hops: dict[tuple[str, str, str], dict[str, float]] = {}
        self.unserved: dict[tuple[str, int, str, Reason, str], float] = {}
        self.diagnostics: list[Diagnostic] = []

    def demand(self, address: str, op: str, action: str, node: str, value: float, op_value: float,
               dimension: str | None = None) -> None:  # fmt: skip
        dim = dimension or str(dimension_of(op))
        amount = value * SECONDS_PER_MONTH if dim == Dimension.STORAGE_BYTES else value
        factor = amount / op_value if op_value else 0.0
        slot = self.contrib.setdefault((address, dim), {})
        old, _ = slot.get((action, op, node), (0.0, factor))
        if self.defs.factors and op_value:  # several steps of one request add up
            factor = (old + amount) / op_value
        slot[(action, op, node)] = (old + amount, factor)

    def handled(self, address: str, op: str, action: str, node: str, value: float,
                op_value: float) -> None:  # fmt: skip
        rates = self.op_rates.setdefault((address, op), {})
        rates[action] = rates.get(action, 0.0) + value
        if op in _NETWORK_OPS:
            self.demand(address, op, action, node, value, op_value, Dimension.NETWORK_BPS)
        else:
            self.demand(address, op, action, node, value, op_value)

    def lose(self, op: str, index: int, action: str, reason: Reason, target: str,
             units: float) -> None:  # fmt: skip
        """Count units of an operation that nothing serves, of all the action's units of it."""
        key = (op, index, action, reason, target)
        units *= self.defs.factors.get(index, 1.0)
        self.unserved[key] = self.unserved.get(key, 0.0) + units

    def flow(self, source: str, target: str, via: str | None, bytes_per_s: float,
             assumed: bool = False) -> None:  # fmt: skip
        if bytes_per_s <= 0:
            return
        key = (source, target, via, assumed)
        self.flows[key] = self.flows.get(key, 0.0) + bytes_per_s
        by_action = self.flow_bytes.setdefault((source, target), {})
        by_action[self.action] = by_action.get(self.action, 0.0) + bytes_per_s

    def leaving(self, pair: Pair) -> Sequence[str]:
        """Return what a call goes through when it leaves its network; empty when that is free.

        Where the code does not say it, a warning does.
        """
        gateways = self.gateways.get(pair.source, ())
        source, target = self.resources.get(pair.source), self.resources.get(pair.target)
        way = self.ways.get(pair.source)
        if source is None or target is None:
            return ()
        leaves = source.provider != target.provider
        if way is None:
            return gateways if leaves else ()
        gateways = way.gateways
        service = None if leaves else outside_service(target.type)
        regions = self.region_of(pair.source), self.region_of(pair.target)
        far = None not in regions and regions[0] != regions[1]
        if not leaves and service is None and (not far or way.joined):
            return ()
        if service is not None:
            for name in (pair.target, service):
                if name in way.past and not (far and name == service):
                    return way.past[name]
        said = way.unclear
        if said is None and service is not None and gateways and not far:
            said = way.notes.get(service) or way.notes.get(ANY_SERVICE)
        if said is not None:
            self._open_way(pair, said, counted=bool(gateways))
        return gateways

    def _open_way(self, pair: Pair, said: str, *, counted: bool) -> None:
        source, target = base_of(pair.source), base_of(pair.target)
        end = (
            "It is counted through the NAT gateway"
            if counted
            else "If it goes through a NAT gateway, each GB costs extra and is not counted here"
        )
        message = (
            f"how traffic from {source} to {target} leaves the network is not certain: {said}. "
            f"{end}; name the way with via"
        )
        found = Diagnostic(level="warning", path=f"network.{source}", message=message)
        if all(d.path != found.path or said not in d.message for d in self.diagnostics):
            self.diagnostics.append(found)

    def same_zone(self, source: str, target: str) -> bool:
        """Whether both ends are resources known to run in one and the same zone.

        A call between them is never charged as transfer, so its assumed bytes make no flow.
        """
        zone = self.resolver.zone(source)
        return zone is not None and zone == self.resolver.zone(target)

    def edge(self, source: str, target: str, op: str) -> None:
        if self.resolver.is_resource(source) and self.resolver.is_resource(target):
            self.edges.add((source, target, op))

    def hop(self, source: str, target: str, op: str, action: str, value: float) -> None:
        if value <= 0 or source == target:
            return
        known = self.resolver.is_resource
        if not (source == EXTERNAL or known(source)) or not (target == EXTERNAL or known(target)):
            return
        by_action = self.hops.setdefault((source, target, op), {})
        by_action[action] = by_action.get(action, 0.0) + value


def _home(
    relations: list[tuple[int, RelationDef]], resolver: TargetResolver
) -> tuple[dict[str, float], set[str]]:
    """Return where API requests end (as fractions) and every address on their route."""
    home: dict[str, float] = {}
    route: set[str] = set()
    for _, relation in relations:
        walk = walk_relation(resolver, relation, {EXTERNAL: 1.0})
        route |= walk.route
        for address, fraction in walk.last.items():
            home[address] = home.get(address, 0.0) + fraction
    total = sum(home.values())
    return ({a: f / total for a, f in sorted(home.items())} if total else {}), route


class _Starts:
    """Where each action's units of an operation start (see the module docstring)."""

    def __init__(
        self,
        defs: CompiledDefinitions,
        resolver: TargetResolver,
        api_relations: list[tuple[int, RelationDef]],
        named: Mapping[str, frozenset[str]],
        state: _Routing,
    ) -> None:
        self.defs = defs
        self.resolver = resolver
        self.entries: dict[str | None, list[tuple[int, RelationDef]]] = {}
        """Where API requests go, by action; ``None`` holds the relations that name none."""
        for index, relation in api_relations:
            for name in sorted(set(relation.actions)) if relation.actions else [None]:
                self.entries.setdefault(name, []).append((index, relation))
        self.api_named = named.get(Operation.API_REQUEST, frozenset())
        self.state = state
        self.homes: dict[tuple[int, ...], tuple[dict[str, float], set[str]]] = {}
        self.runs_on: dict[str, dict[str, float]] = {}
        self.nowhere: dict[str, str | None] = {}

    def of(self, action: str, op: str, first: list[str], makes_requests: bool) -> dict[str, float]:
        """Return the start distribution of ``action``'s units of ``op``."""
        on = self._runs_on(action)
        if on:
            return on
        if op == Operation.API_REQUEST or not makes_requests:
            return self._outside(action)
        home, route = self._home(action)
        if op in _NETWORK_OPS and set(first) & route:
            return self._outside(
                action
            )  # the client's bytes, also when no load balancer is in front
        if not home or (set(first) & route and not set(first) <= home.keys()):
            return {EXTERNAL: 1.0}
        return home

    def _outside(self, action: str) -> dict[str, float]:
        """Return where requests come from: clients, or the balancer that makes the copies."""
        part = self.defs.parts.get(action)
        if part is None or not part.begins:
            return {EXTERNAL: 1.0}
        found = [a for a in self.resolver.resolve(part.begins) if a not in self.resolver.excluded]
        return {a: 1.0 / len(found) for a in found} if found else {EXTERNAL: 1.0}

    def missing(self, action: str) -> str | None:
        """Return what the action runs on or enters at when the stack has no such thing.

        Nobody does that work then, so it puts no load and no traffic on anything. None when
        all is there.
        """
        if action not in self.nowhere:
            doc = self.defs.doc.actions.get(action)
            named = [doc.runs_on, doc.request.at if doc.request else None] if doc else []
            gone = [t for t in named if t is not None and not self.resolver.resolve(t)]
            self.nowhere[action] = target_key(gone[0]) if gone else None
        return self.nowhere[action]

    def _home(self, action: str) -> tuple[dict[str, float], set[str]]:
        relations = self.entries.get(action if action in self.api_named else None, [])
        key = tuple(i for i, _ in relations)
        if key not in self.homes:
            self.homes[key] = _home(relations, self.resolver)
        return self.homes[key]

    def _runs_on(self, action: str) -> dict[str, float]:
        if action in self.runs_on:
            return self.runs_on[action]
        found: dict[str, float] = {}
        target = self.defs.doc.actions[action].runs_on if action in self.defs.doc.actions else None
        if target is not None:
            matched = self.resolver.resolve(target)
            available = [a for a in matched if a not in self.resolver.excluded]
            found = {a: 1.0 / len(available) for a in available}
            if matched and not available:
                message = (
                    f"every resource {target_key(target)} names is switched off; "
                    "its operations start outside the stack"
                )
                path = f"actions.{action}.runs_on"
                self.state.diagnostics.append(
                    Diagnostic(level="warning", path=path, message=message)
                )
        self.runs_on[action] = found
        return found


class Router:
    """Routes the operations of a definition set to the resources of a graph."""

    def route(
        self,
        defs: CompiledDefinitions,
        rates: Mapping[str, tuple[float, str]],
        graph: RoutingGraph,
        excluded: frozenset[str],
        peak_factor: float,
        trace: TraceStore,
        steady: Collection[str] = (),
    ) -> RoutingResult:
        """Route every operation; see the module docstring.

        Args:
            defs: The compiled definitions.
            rates: Each action's events per second at average load, with its trace node.
            graph: The stack graph.
            excluded: Addresses switched off in the scenario.
            peak_factor: Peak load as a multiple of average.
            trace: Where demand nodes are added.
            steady: Actions that are no busier at the peak.

        Returns:
            Demand, flows, edges and unserved demand.
        """
        resolver = TargetResolver(graph.resources, graph.zone_of, excluded)
        state = _Routing(defs, resolver, graph)
        units = self._units(defs, rates, trace, state)
        by_op: dict[str, list[tuple[int, RelationDef]]] = {}
        for index, relation in enumerate(defs.relations):
            by_op.setdefault(relation.op, []).append((index, relation))
        named = {
            op: frozenset(a for _, r in rels for a in (r.actions or ()))
            for op, rels in by_op.items()
        }
        for op in sorted(units.keys() - by_op.keys()):
            message = f"no relation routes {op}; it puts demand on no resource"
            state.diagnostics.append(Diagnostic(level="warning", path=f"ops.{op}", message=message))
        starts = _Starts(defs, resolver, by_op.get(Operation.API_REQUEST, []), named, state)
        api_actions = {action for action, _, _ in units.get(Operation.API_REQUEST, [])}
        for op in sorted(units.keys() & by_op.keys()):
            relations = by_op[op]
            # A request gives each action relations of its own, so an action is looked up.
            by_action = {unit[0]: unit for unit in units[op]}
            others = [unit for unit in units[op] if unit[0] not in named[op]]
            for_others = any(not r.actions for _, r in relations)
            for action in by_action:
                if action not in named[op] and not for_others:
                    message = (
                        f"no relation routes {op} for {action}; the relations name other actions"
                    )
                    path = f"actions.{action}.ops.{op}"
                    state.diagnostics.append(
                        Diagnostic(level="warning", path=path, message=message)
                    )
            for index, relation in relations:
                first = resolver.resolve(relation.to) if relation.to is not None else []
                walks: dict[tuple[tuple[str, float], ...], tuple[Walk, Mapping[str, float]]] = {}
                mine = (
                    [by_action[a] for a in sorted(set(relation.actions)) if a in by_action]
                    if relation.actions
                    else others
                )
                for action, value, node in mine:
                    nowhere = starts.missing(action)
                    if nowhere is not None:
                        state.lose(op, index, action, "no_match", nowhere, value)
                        continue
                    start = starts.of(action, op, first, action in api_actions)
                    key = tuple(sorted(start.items()))
                    if key not in walks:
                        walks[key] = (walk_relation(resolver, relation, start), start)
                    walk, sources = walks[key]
                    self._apply(state, index, relation, action, value, node, walk, sources)
        return self._result(state, peak_factor, trace, frozenset(steady))

    @staticmethod
    def _units(
        defs: CompiledDefinitions,
        rates: Mapping[str, tuple[float, str]],
        trace: TraceStore,
        state: _Routing,
    ) -> dict[str, list[tuple[str, float, str]]]:
        units: dict[str, list[tuple[str, float, str]]] = {}
        for action in sorted(defs.amounts):
            if action not in rates:
                continue
            rate, rate_node = rates[action]
            for op, amount in sorted(defs.amounts[action].items()):
                if op in CONCURRENCY_OPERATIONS:
                    latency = defs.latency_ms.get(action)
                    if latency is None:
                        message = f"{op} needs latency_ms; it gets no demand without it"
                        path = f"actions.{action}.latency_ms"
                        state.diagnostics.append(
                            Diagnostic(level="warning", path=path, message=message)
                        )
                        continue
                    value = rate * latency / 1000 * amount
                    expression = f"{action} rate * {latency:g} ms / 1000 * {amount:g}"
                else:
                    value = rate * amount
                    expression = f"{action} rate * {amount:g}"
                node = trace.add(
                    f"{op} from {action}",
                    value,
                    _op_unit(op),
                    expression=expression,
                    children=(rate_node,),
                )
                units.setdefault(op, []).append((action, value, node))
        return units

    @staticmethod
    def _apply(
        state: _Routing,
        index: int,
        relation: RelationDef,
        action: str,
        value: float,
        node: str,
        walk: Walk,
        sources: Mapping[str, float],
    ) -> None:
        op = relation.op
        state.action = action
        full = value
        value *= state.defs.factors.get(index, 1.0)
        carries = op in _FLOW_BYTE_OPS
        each = state.defs.bytes_each.get(index)
        assumed = False
        size = state.defs.sizes.get(index)
        if size is not None:
            each, assumed = size[1] if op in _READ_OPS else size[0], size[2]
        if each is None and not carries and op in DEFAULT_BYTES_EACH:
            each, assumed = float(DEFAULT_BYTES_EACH[op]), True
        units = _request_units(op, each, relation)
        latency = state.defs.latency_ms.get(action) if op in _TIMED_OPS else None
        latency = state.defs.call_ms.get(index, latency)
        per_call_ms = float(ceil(latency)) if latency else 0.0
        for address, fraction in sorted(walk.handled.items()):
            state.handled(address, op, action, node, value * fraction, full)
            slot = (address, op)
            if units:
                state.request_units[slot] = (
                    state.request_units.get(slot, 0.0) + value * fraction * units
                )
            if each is not None and not carries:
                state.call_bytes[slot] = state.call_bytes.get(slot, 0.0) + value * fraction * each
            if per_call_ms:
                timed = value * fraction * per_call_ms
                state.call_ms[slot] = state.call_ms.get(slot, 0.0) + timed
                busy = state.busy_ms.setdefault(slot, {})
                busy[action] = busy.get(action, 0.0) + timed
        for lost in walk.lost:
            state.lose(op, index, action, lost.reason, lost.target, full * lost.fraction)
        if relation.vias() and not carries and each is None and op != Operation.BYTES_STORED:
            message = f"{op} names a via but carries no bytes; set bytes_each"
            diagnostic = Diagnostic(
                level="warning", path=f"relations[{index}].bytes_each", message=message
            )
            if diagnostic not in state.diagnostics:
                state.diagnostics.append(diagnostic)
        via_share: dict[str, list[tuple[str, float]]] = {}
        for source, via, fraction in walk.via:
            via_share.setdefault(source, []).append((via, fraction / sources[source]))
            state.hop(source, via, op, action, value * fraction)
            if relation.to is None:
                state.hop(via, EXTERNAL, op, action, value * fraction)
            per_unit = 1.0 if carries else each
            if per_unit is None:
                continue
            state.edge(source, via, op)
            if size is not None and relation.to is not None:  # a call, and its answer
                ways = [(size[0], False), (size[1], True)]
            else:
                ways = [(per_unit, op == Operation.BYTES_OUT)]
            for moved, inbound in ways:
                if moved <= 0:
                    continue
                bytes_per_s = value * fraction * moved
                state.demand(via, op, action, node, bytes_per_s, full, Dimension.NETWORK_BPS)
                if relation.to is None:
                    Router._via_only(state, op, source, via, bytes_per_s, assumed)
                else:
                    Router._to_via(state, source, via, bytes_per_s, inbound, assumed)
        reverse = op == Operation.BYTES_OUT
        for pair in walk.pairs:
            state.edge(pair.source, pair.target, op)
            state.hop(pair.source, pair.target, op, action, value * pair.fraction)
            if size is not None:
                if pair.first_hop:
                    moved = value * pair.fraction
                    Router._call(state, op, pair, via_share, moved, size, (action, node, full))
                continue
            if carries:
                pair_bytes = 1.0
            elif pair.first_hop and each is not None and not (assumed and pair.source == EXTERNAL):
                # A counted call moves its bytes on the first hop only: replication to a
                # standby or a replica is the store's own traffic.
                pair_bytes = each
            else:
                continue
            bytes_per_s = value * pair.fraction * pair_bytes
            # A read's bytes are nearly all answer. Between platforms the direction decides
            # who pays, so they flow from the store; inside one it makes no difference.
            answer = op in _READ_OPS and state.resolver.other_provider(pair.source, pair.target)
            back = reverse or answer
            ends = (pair.target, pair.source) if back else (pair.source, pair.target)
            shares = via_share.get(pair.source) if pair.first_hop else None
            if not shares:
                shares = Router._gateways(
                    state, op, pair, bytes_per_s, back, assumed, (action, node, full)
                )
            if not shares:
                if not (assumed and state.same_zone(pair.source, pair.target)):
                    state.flow(ends[0], ends[1], None, bytes_per_s, assumed)
                continue
            for via, share in shares:
                state.flow(ends[0], ends[1], via, bytes_per_s * share, assumed)

    @staticmethod
    def _call(
        state: _Routing,
        op: str,
        pair: Pair,
        via_share: Mapping[str, list[tuple[str, float]]],
        calls: float,
        size: tuple[float, float, bool],
        origin: tuple[str, str, float],
    ) -> None:
        """Add the two flows of a request's step: what it sends, and the answer."""
        send, receive, assumed = size
        if assumed and state.same_zone(pair.source, pair.target):
            return
        for moved, back in ((calls * send, False), (calls * receive, True)):
            if moved <= 0:
                continue
            ends = (pair.target, pair.source) if back else (pair.source, pair.target)
            shares = via_share.get(pair.source) or Router._gateways(
                state, op, pair, moved, back, assumed, origin
            )
            if not shares:
                state.flow(ends[0], ends[1], None, moved, assumed)
            for via, share in shares:
                state.flow(ends[0], ends[1], via, moved * share, assumed)

    @staticmethod
    def _gateways(
        state: _Routing,
        op: str,
        pair: Pair,
        bytes_per_s: float,
        inbound: bool,
        assumed: bool,
        origin: tuple[str, str, float],
    ) -> list[tuple[str, float]]:
        """Return the gateways or endpoints traffic out of the network goes through, with shares.

        They come from the caller's subnet, so a definition need not name them. Each gets the
        bytes as demand, and the leg to a gateway is priced when it is in another zone.
        """
        found = [g for g in state.leaving(pair) if g not in state.resolver.excluded]
        if not found:
            return []
        action, node, full = origin
        shares = [(gateway, 1.0 / len(found)) for gateway in found]
        for gateway, share in shares:
            moved = bytes_per_s * share
            state.demand(gateway, op, action, node, moved, full, Dimension.NETWORK_BPS)
            state.edge(pair.source, gateway, op)
            if state.resources[gateway].type not in _ENDPOINTS:  # free across zones
                Router._to_via(state, pair.source, gateway, moved, inbound, assumed)
        return shares

    @staticmethod
    def _via_only(state: _Routing, op: str, source: str, via: str, bytes_per_s: float,
                  assumed: bool) -> None:  # fmt: skip
        local = via if source == EXTERNAL else source
        inbound = op == Operation.BYTES_IN
        if inbound:
            state.flow(EXTERNAL, local, via, bytes_per_s, assumed)
        else:
            state.flow(local, EXTERNAL, via, bytes_per_s, assumed)
        Router._to_via(state, source, via, bytes_per_s, inbound, assumed)

    @staticmethod
    def _to_via(state: _Routing, source: str, via: str, bytes_per_s: float, inbound: bool,
                assumed: bool) -> None:  # fmt: skip
        """Add the leg from ``source`` to ``via`` when they are not known to share a zone.

        The leg carries the same bytes as the flow through ``via``, so cross-zone transfer to
        the gateway is priced whatever is beyond it: the internet, or a regional service such
        as S3 or CloudWatch Logs reached through a NAT gateway.
        """
        if source == EXTERNAL:
            return
        way = state.ways.get(source)
        if way is not None and way.in_zone and via in way.gateways:
            return
        zone, via_zone = state.resolver.zone(source), state.resolver.zone(via)
        if zone is None or zone != via_zone:
            if inbound:
                state.flow(via, source, None, bytes_per_s, assumed)
            else:
                state.flow(source, via, None, bytes_per_s, assumed)

    @staticmethod
    def _result(
        state: _Routing, peak_factor: float, trace: TraceStore, steady: frozenset[str]
    ) -> RoutingResult:
        demand: dict[tuple[str, str], DemandFigure] = {}
        for key in sorted(state.contrib):
            address, dimension = key
            parts = state.contrib[key]
            total = sum(amount for amount, _ in parts.values())
            by_action: dict[str, float] = {}
            for (action, _, _), (amount, _) in parts.items():
                by_action[action] = by_action.get(action, 0.0) + amount
            terms = [
                f"{action}.{op} * {factor:.6g}" for (action, op, _), (_, factor) in parts.items()
            ]
            if len(terms) > _MAX_TERMS:
                terms = [*terms[:_MAX_TERMS], f"... {len(terms) - _MAX_TERMS} more"]
            node = trace.add(
                f"{dimension} demand on {address} (average)",
                total,
                _dimension_unit(dimension),
                expression=" + ".join(terms),
                children=sorted({n for (_, _, n) in parts}, key=lambda n: int(n[1:])),
                ref=address,
            )
            calm = sum(amount for action, amount in by_action.items() if action in steady)
            grows = dimension != Dimension.STORAGE_BYTES
            peak = (total - calm) * peak_factor + calm if grows else total
            demand[key] = DemandFigure(
                per_s_avg=total,
                per_s_peak=peak,
                trace_id=node,
                by_action=dict(sorted(by_action.items())),
            )
        flows = [
            Flow(source=s, target=t, via=v, bytes_per_month=b * SECONDS_PER_MONTH, assumed=a)
            for (s, t, v, a), b in sorted(state.flows.items(), key=_flow_order)
        ]
        unserved = [
            Unserved(
                operation=op,
                relation_index=index,
                action=action,
                per_s_avg=amount,
                reason=reason,
                target=target,
                path=state.defs.relation_path(index),
            )
            for (op, index, action, reason, target), amount in sorted(state.unserved.items())
        ]
        edges = [
            Edge(source=s, target=t, kind=EdgeKind.DATA_FLOW, attribute=op)
            for s, t, op in sorted(state.edges)
        ]
        hops = [
            Hop(
                source=s,
                target=t,
                operation=op,
                unit=_op_unit(op),
                per_s_avg=sum(by_action.values()),
                by_action=dict(sorted(by_action.items())),
            )
            for (s, t, op), by_action in sorted(state.hops.items())
        ]
        return RoutingResult(
            demand=demand,
            op_rates={k: dict(sorted(v.items())) for k, v in sorted(state.op_rates.items())},
            flows=flows,
            unserved=unserved,
            edges=edges,
            hops=hops,
            flow_bytes={k: dict(sorted(v.items())) for k, v in sorted(state.flow_bytes.items())},
            request_units={k: v for k, v in sorted(state.request_units.items()) if v > 0},
            call_bytes={k: v for k, v in sorted(state.call_bytes.items()) if v > 0},
            call_ms={k: v for k, v in sorted(state.call_ms.items()) if v > 0},
            busy_ms={k: dict(sorted(v.items())) for k, v in sorted(state.busy_ms.items())},
            diagnostics=state.diagnostics,
            peak_factor=peak_factor,
            steady=sorted(steady),
        )
