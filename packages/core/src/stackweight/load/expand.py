"""Turn an action's ``request`` into the operations and relations the router works with.

Each step becomes one relation that names the action, with the part of the action's units it
takes (:attr:`Expansion.factors`) and the bytes it sends and receives
(:attr:`Expansion.sizes`). Routing, pricing, sweeps and the diagram then need nothing of their
own for requests.

The handler's time is the sum of its steps: CPU time, plus the wait for each answer, with
steps marked ``alongside`` running together with the one before. A function is billed for all
of it, which is why the wait for a slow service costs money. Waits that are not given are
assumed (:data:`ASSUMED_WAIT_MS`), and so are the sizes of calls (:data:`ASSUMED_BYTES`);
:class:`StepPlan` says which.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Protocol

from stackweight.load.handoff import Call
from stackweight.load.operations import Operation
from stackweight.load.parts import owner_of
from stackweight.load.request_schema import RequestDef, StepDef, StepKind
from stackweight.load.schema import ActionDef, HopDef, RelationDef
from stackweight.load.services_schema import SERVICE_PREFIX, ServiceDef
from stackweight.load.targets_schema import SelectorDef, Target

__all__ = [
    "ASSUMED_BYTES",
    "ASSUMED_WAIT_MS",
    "Awaited",
    "Expansion",
    "RequestPlan",
    "StepPlan",
    "expand_calls",
    "expand_request",
    "is_function",
]

_OPERATIONS: Final[Mapping[StepKind, Operation]] = {
    "compute": Operation.CPU_MS,
    "cache_read": Operation.CACHE_READ,
    "cache_write": Operation.CACHE_WRITE,
    "db_read": Operation.DB_READ,
    "db_write": Operation.DB_WRITE,
    "object_get": Operation.OBJECT_GET,
    "object_put": Operation.OBJECT_PUT,
    "queue_message": Operation.QUEUE_MESSAGE,
    "function": Operation.FUNCTION_INVOCATION,
    "call": Operation.SERVICE_CALL,
    "scan": Operation.SERVICE_CALL,
    "push_notification": Operation.PUSH_NOTIFICATION,
}

ASSUMED_WAIT_MS: Final[Mapping[StepKind, float]] = {
    "cache_read": 1,
    "cache_write": 1,
    "db_read": 5,
    "db_write": 5,
    "object_get": 30,
    "object_put": 50,
    "queue_message": 10,
    "function": 100,
    "call": 200,
    "scan": 2000,
    "push_notification": 100,
}
"""How long a step waits when the definition does not say, in milliseconds."""

ASSUMED_BYTES: Final[Mapping[StepKind, tuple[float, float]]] = {
    "cache_read": (100, 1024),
    "cache_write": (1024, 0),
    "db_read": (256, 2048),
    "db_write": (1024, 0),
    "queue_message": (1024, 0),
    "function": (1024, 1024),
    "call": (1024, 3072),
    "scan": (1024, 2048),
    "push_notification": (1024, 0),
}
"""Bytes a call sends and receives when the definition says neither."""

_FUNCTION_TYPES: Final = re.compile(
    r"(?:^|[.:\s])(?:aws_lambda_function|azurerm_(?:linux|windows)_function_app"
    r"|google_cloudfunctions2?_function|cloudflare_workers?_script|cloudflare_pages_project"
    r"|vercel_project|netlify_site|supabase_edge_function|supabase_project)(?:$|[.\[\s])"
)
_MIB: Final = 1024 * 1024


@dataclass(frozen=True, slots=True)
class StepPlan:
    """One step, with every figure filled in.

    Attributes:
        do: What the step does.
        operation: The operation it puts on its target; a scan is a call that also reads
            data (``scan_bytes``).
        target: What it runs on.
        amount: Units per request: calls or CPU milliseconds, times ``share``.
        time_ms: CPU or waiting time of the step when it runs, all its calls together.
        starts_ms: When it starts after the request arrives, on average.
        send: Bytes sent per call.
        receive: Bytes received per call.
        scan: Bytes one query reads where it is kept, for a scan.
        share: The part of requests that run it.
        times: Calls per request that runs it.
        label: The name shown, when given.
        assumed: The names of the figures the definition left out.
        distance_ms: The part of ``time_ms`` that is network between two regions.
        relation: The index of its relation among the expansion's.
    """

    do: StepKind
    operation: str
    target: Target
    amount: float
    time_ms: float
    starts_ms: float
    send: float
    receive: float
    scan: float
    share: float
    times: float
    label: str | None
    assumed: tuple[str, ...]
    relation: int
    distance_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class Awaited:
    """Work of another action that the request waits for.

    Attributes:
        action: The action.
        ms: How long it takes in all when nothing queues.
        share: The part of the requests that wait for it.
        times: The runs of it, one after the other.
    """

    action: str
    ms: float
    share: float
    times: float = 1.0


@dataclass(frozen=True, slots=True)
class RequestPlan:
    """One action's request, ready to be traced.

    Attributes:
        at: Where it is handled.
        path: What it passes through first.
        inside: The work starts inside the stack, not with a client.
        body: Bytes from the client.
        reply: Bytes to the client.
        handler_ms: Average time from arrival to reply at the handler.
        compute_ms: CPU time of it, at the handler.
        steps: The steps in order.
        awaits: The actions it sets off and waits for, after its steps.
    """

    at: Target
    path: tuple[Target, ...]
    inside: bool
    body: float
    reply: float
    handler_ms: float
    compute_ms: float
    steps: tuple[StepPlan, ...]
    awaits: tuple[Awaited, ...] = ()


@dataclass(slots=True)
class Expansion:
    """The operations and relations made from one action's request.

    Attributes:
        amounts: Units per event of each operation.
        relations: The relations, each naming the action.
        paths: Where each relation comes from in the definition.
        factors: The part of the operation's units each relation takes, by relation.
        sizes: Bytes sent and received per call, and whether they are assumed, by relation.
        call_ms: For steps that run another function, how long each call runs, by relation.
        plan: The request with every figure filled in.
    """

    amounts: dict[str, float] = field(default_factory=dict)
    relations: list[RelationDef] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)
    factors: list[float] = field(default_factory=list)
    sizes: dict[int, tuple[float, float, bool]] = field(default_factory=dict)
    call_ms: dict[int, float] = field(default_factory=dict)
    plan: RequestPlan | None = None


def is_function(target: Target, services: Mapping[str, ServiceDef]) -> bool:
    """Whether a target runs code only when it is called, so each request invokes it."""
    if isinstance(target, SelectorDef):
        return _FUNCTION_TYPES.search(target.type) is not None
    if target.startswith(SERVICE_PREFIX):
        service = services.get(target.removeprefix(SERVICE_PREFIX))
        return service is not None and _FUNCTION_TYPES.search(service.type or "") is not None
    return _FUNCTION_TYPES.search(target) is not None


def _chain(targets: list[Target]) -> tuple[Target, HopDef | None]:
    """Return a path as a first target and the hops after it."""
    then: HopDef | None = None
    for target in reversed(targets[1:]):
        then = HopDef(to=target, then=then)
    return targets[0], then


def _wait(step: StepDef, services: Mapping[str, ServiceDef]) -> tuple[float, bool]:
    """Return how long one call takes, and whether that is assumed."""
    if step.wait is not None:
        return step.wait, False
    if isinstance(step.to, str) and step.to.startswith(SERVICE_PREFIX):
        service = services.get(step.to.removeprefix(SERVICE_PREFIX))
        if service is not None and service.latency is not None:
            return service.latency, False
    return ASSUMED_WAIT_MS.get(step.do, 0.0), True


def _sizes(step: StepDef) -> tuple[float, float, bool]:
    if step.send is None and step.receive is None:
        send, receive = ASSUMED_BYTES.get(step.do, (0.0, 0.0))
        return send, receive, True
    return step.send or 0.0, step.receive or 0.0, False


def expand_request(
    name: str,
    action: ActionDef,
    services: Mapping[str, ServiceDef],
    *,
    calls: Sequence[Call] = (),
    awaits: Sequence[Awaited] = (),
    delays: Mapping[tuple[str, int], float] | None = None,
) -> Expansion:
    """Expand ``action``'s request; the action must have one.

    Args:
        name: The action's name.
        action: The action.
        services: The definition's services, for their latency and type.
        calls: Messages it sends or takes beside its steps.
        awaits: Actions it sets off and waits for.
        delays: Milliseconds a call spends between regions, by action and step. They are
            added to a wait that is assumed; one that was measured has them in it.
    """
    request = action.request
    if request is None:
        msg = f"action {name} has no request"
        raise ValueError(msg)
    at = request.at if request.at is not None else action.runs_on
    if at is None:  # the schema asks for one of the two
        msg = f"action {name} has nowhere to run"
        raise ValueError(msg)
    out = Expansion()
    base = f"actions.{owner_of(name)}.request"
    pieces: list[_Piece] = []

    def relate(op: str, amount: float, to: Target, path: str, then: HopDef | None = None,
               via: Target | None = None) -> int:  # fmt: skip
        relation = RelationDef(op=op, to=to, then=then, via=via, actions=[name])
        pieces.append((op, amount, relation, path))
        return len(pieces) - 1

    inside = action.runs_on is not None
    if not inside:
        first, then = _chain([*request.path, at])
        moves: tuple[tuple[str, float, str], ...] = (
            (Operation.BYTES_IN, request.body, "body"),
            (Operation.BYTES_OUT, request.reply, "reply"),
        )
        relate(Operation.API_REQUEST, 1.0, first, f"{base}.at", then)
        for op, moved, where in moves:
            if moved > 0:
                relate(op, moved, first, f"{base}.{where}", then)
    if is_function(at, services):
        relate(Operation.FUNCTION_INVOCATION, 1.0, at, f"{base}.at")
    if request.memory:
        relate(Operation.MEMORY_MB, request.memory / _MIB, at, f"{base}.memory")
    far = {i: ms for (action_name, i), ms in (delays or {}).items() if action_name == name}
    steps, handler_ms, compute_ms = _steps(request, at, services, base, relate, out, far)
    handler_ms += sum(a.ms * a.share for a in awaits)
    _add_calls(pieces, calls, name, out)
    _collect(pieces, out)
    out.plan = RequestPlan(
        at=at,
        path=tuple(request.path),
        inside=inside,
        body=request.body,
        reply=request.reply,
        handler_ms=handler_ms,
        compute_ms=compute_ms,
        steps=tuple(steps),
        awaits=tuple(awaits),
    )
    return out


type _Piece = tuple[str, float, RelationDef, str]


def _add_calls(pieces: list[_Piece], calls: Sequence[Call], name: str, out: Expansion) -> None:
    for call in calls:
        op = call.operation
        out.sizes[len(pieces)] = (call.send, call.receive, call.assumed)
        pieces.append((op, call.amount, RelationDef(op=op, to=call.to, actions=[name]), call.path))


def _collect(pieces: Sequence[_Piece], out: Expansion) -> None:
    totals: dict[str, float] = {}
    for op, amount, _, _ in pieces:
        totals[op] = totals.get(op, 0.0) + amount
    out.amounts = totals
    for op, amount, relation, path in pieces:
        out.relations.append(relation)
        out.paths.append(path)
        out.factors.append(amount / totals[op] if totals[op] > 0 else 0.0)


def expand_calls(name: str, calls: Sequence[Call]) -> Expansion:
    """Expand the messages of an action that is given as a list of operations."""
    out, pieces = Expansion(), list[_Piece]()
    _add_calls(pieces, calls, name, out)
    _collect(pieces, out)
    return out


class _Relate(Protocol):
    """Adds one relation of the request; returns its index."""

    def __call__(
        self,
        op: str,
        amount: float,
        to: Target,
        path: str,
        then: HopDef | None = None,
        via: Target | None = None,
    ) -> int: ...


def _steps(
    request: RequestDef,
    at: Target,
    services: Mapping[str, ServiceDef],
    base: str,
    relate: _Relate,
    out: Expansion,
    far: Mapping[int, float],
) -> tuple[list[StepPlan], float, float]:
    steps: list[StepPlan] = []
    clock = group_start = compute_ms = 0.0
    for i, step in enumerate(request.steps):
        target = step.to if step.to is not None else at
        op = _OPERATIONS[step.do]
        per_run = step.times
        assumed: list[str] = []
        distance = 0.0
        if step.do == "compute":
            busy = (step.time or 0.0) * step.times
            per_run = busy
            if target == at:
                compute_ms += busy * step.share
        else:
            wait, guessed = _wait(step, services)
            if guessed:
                distance = far.get(i, 0.0) * step.times
            busy = wait * step.times + distance
            if guessed:
                assumed.append("wait")
            if step.scan:
                scanned = step.scan * step.times * step.share
                relate(Operation.SCAN_BYTES, scanned, target, f"{base}.steps[{i}]")
        index = relate(op, per_run * step.share, target, f"{base}.steps[{i}]", via=step.via)
        send = receive = 0.0
        if step.do != "compute":
            send, receive, guessed = _sizes(step)
            if guessed:
                assumed.append("size")
            out.sizes[index] = (send, receive, guessed)
            if step.do == "function":
                out.call_ms[index] = busy / step.times if step.times else 0.0
        starts = group_start if step.alongside and steps else clock
        group_start = starts
        clock = max(clock, starts + busy * step.share)
        steps.append(
            StepPlan(
                do=step.do,
                operation=op,
                target=target,
                amount=per_run * step.share,
                time_ms=busy,
                starts_ms=starts,
                send=send,
                receive=receive,
                scan=step.scan or 0.0,
                share=step.share,
                times=step.times,
                label=step.label,
                assumed=tuple(assumed),
                relation=index,
                distance_ms=distance,
            )
        )
    return steps, clock, compute_ms
