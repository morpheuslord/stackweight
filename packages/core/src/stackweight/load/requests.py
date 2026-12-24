"""Follow one request of each action: the steps, the data they move, the time and the cost.

The figures are those the router used, per request and at average load. Cost is each
resource's monthly cost divided among actions by their share of its operations, the same
division as :class:`~stackweight.load.division.DivisionMatrix`, then among the action's steps
on that resource.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.division import DivisionMatrix, counted
from stackweight.load.expand import RequestPlan, StepPlan
from stackweight.load.routing import RoutingResult
from stackweight.load.targets import ResourceGraph, resolve_target, target_key
from stackweight.load.targets_schema import Target
from stackweight.units import SECONDS_PER_MONTH

__all__ = ["RequestTrace", "StepTrace", "request_costs", "request_traces"]


type _Matcher = Callable[[Target], list[str]]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class StepTrace(_Model):
    """One step of a request.

    Attributes:
        do: What the step does.
        label: The name given in the definition, or None.
        operation: The operation it puts on its targets.
        target: The target as the definition writes it.
        targets: The addresses it matches.
        share: The part of requests that run it.
        times: Calls per request that runs it.
        per_s_avg: Times a second the step runs, at average load, all its calls counted.
        starts_ms: When it starts after the request arrives.
        time_ms: How long it takes when it runs: CPU time, or waiting for the answers.
        send_bytes: Bytes one call sends.
        receive_bytes: Bytes one call brings back.
        scan_bytes: Bytes one query reads where the data is kept.
        assumed: The figures the definition left out (``wait``, ``size``).
        usd_per_month: The step's part of the monthly cost of what it uses; None without
            prices, or when nothing it uses has a known price.
    """

    do: str
    label: str | None
    operation: str
    target: str
    targets: list[str]
    share: float
    times: float
    per_s_avg: float
    starts_ms: float
    time_ms: float
    send_bytes: float
    receive_bytes: float
    scan_bytes: float
    assumed: list[str]
    usd_per_month: Decimal | None = None


class RequestTrace(_Model):
    """One action's request, from arrival to reply.

    Attributes:
        action: The action.
        per_s_avg: Requests per second at average load.
        inside: The work starts inside the stack instead of with a client.
        path: The addresses it passes through first, one list per hop.
        at: The addresses that handle it.
        body_bytes: Bytes the client sends.
        reply_bytes: Bytes sent back to the client.
        handler_ms: Average time from arrival to reply at the handler.
        compute_ms: Average CPU time of it at the handler; the rest is waiting.
        pulled_bytes: Average bytes the steps bring back per request.
        pushed_bytes: Average bytes the steps send out per request.
        steps: The steps in order.
        path_usd_per_month: The action's part of the cost of what the request passes through.
        handler_usd_per_month: Its part of the cost of what handles it.
        usd_per_month: The whole monthly cost of the action, on every resource it uses.
        usd_per_million: That cost per million requests.
        unpriced: What the request uses that has a part with no known price, so the costs
            leave it out.
    """

    action: str
    per_s_avg: float
    inside: bool
    path: list[list[str]]
    at: list[str]
    body_bytes: float
    reply_bytes: float
    handler_ms: float
    compute_ms: float
    pulled_bytes: float
    pushed_bytes: float
    steps: list[StepTrace]
    path_usd_per_month: Decimal | None = None
    handler_usd_per_month: Decimal | None = None
    usd_per_month: Decimal | None = None
    usd_per_million: Decimal | None = None
    unpriced: list[str] = Field(default_factory=list)


def request_traces(
    defs: CompiledDefinitions, rates: Mapping[str, float], graph: ResourceGraph
) -> list[RequestTrace]:
    """Return a trace per action that has a request, in the definition's order.

    Args:
        defs: The compiled definitions.
        rates: Events per second of each action, at average load.
        graph: The graph, for the addresses targets match.
    """

    def matched(target: Target) -> list[str]:
        return resolve_target(target, graph.resources)

    return [_trace(n, plan, rates.get(n, 0.0), matched) for n, plan in defs.plans.items()]


def _trace(name: str, plan: RequestPlan, rate: float, matched: _Matcher) -> RequestTrace:
    steps = [
        StepTrace(
            do=s.do,
            label=s.label,
            operation=s.operation,
            target=target_key(s.target),
            targets=matched(s.target),
            share=s.share,
            times=s.times,
            per_s_avg=rate * s.share * s.times,
            starts_ms=s.starts_ms,
            time_ms=s.time_ms,
            send_bytes=s.send,
            receive_bytes=s.receive,
            scan_bytes=s.scan,
            assumed=list(s.assumed),
        )
        for s in plan.steps
    ]
    return RequestTrace(
        action=name,
        per_s_avg=rate,
        inside=plan.inside,
        path=[matched(target) for target in plan.path],
        at=matched(plan.at),
        body_bytes=plan.body,
        reply_bytes=plan.reply,
        handler_ms=plan.handler_ms,
        compute_ms=plan.compute_ms,
        pulled_bytes=_moved(plan.steps, received=True),
        pushed_bytes=_moved(plan.steps, received=False),
        steps=steps,
    )


def _moved(steps: tuple[StepPlan, ...], *, received: bool) -> float:
    return sum((s.receive if received else s.send) * s.times * s.share for s in steps)


def request_costs(
    traces: list[RequestTrace],
    division: DivisionMatrix,
    routing: RoutingResult,
    unpriced: Collection[str] = (),
) -> list[RequestTrace]:
    """Return the traces with their costs, from a division matrix that has costs.

    Args:
        traces: The requests.
        division: The division matrix, with costs.
        routing: Where the operations go.
        unpriced: Addresses with a part that has no known price.
    """
    if division.usd_per_month is None:
        return traces
    rows = {
        action: dict(zip(division.resources, division.usd_per_month[i], strict=True))
        for i, action in enumerate(division.actions)
    }
    used = {
        action: {a for a, ops in zip(division.resources, division.ops_per_s[i], strict=True) if ops}
        for i, action in enumerate(division.actions)
    }
    unknown = frozenset(unpriced)
    return [
        _with_cost(t, rows.get(t.action, {}), routing, unknown, used.get(t.action, set()))
        for t in traces
    ]


def _with_cost(
    trace: RequestTrace,
    row: Mapping[str, Decimal],
    routing: RoutingResult,
    unknown: frozenset[str],
    used: set[str],
) -> RequestTrace:
    steps = []
    left = dict(row)
    for step in trace.steps:
        usd = Decimal(0)
        if counted(step.operation):
            for address in step.targets:
                mine = routing.op_rates.get((address, step.operation), {}).get(trace.action, 0.0)
                every = sum(
                    by_action.get(trace.action, 0.0)
                    for (where, op), by_action in routing.op_rates.items()
                    if where == address and counted(op)
                )
                same = sum(
                    s.per_s_avg
                    for s in trace.steps
                    if s.operation == step.operation and address in s.targets
                )
                if every <= 0 or same <= 0:
                    continue
                part = Decimal(repr(mine / every * step.per_s_avg / same))
                usd += row.get(address, Decimal(0)) * part
                left[address] = left.get(address, Decimal(0)) - row.get(address, Decimal(0)) * part
        # Nothing known about it: say so instead of a zero.
        missing = usd == 0 and counted(step.operation) and not unknown.isdisjoint(step.targets)
        steps.append(step.model_copy(update={"usd_per_month": None if missing else usd}))
    total = sum(row.values(), Decimal(0))
    monthly = trace.per_s_avg * SECONDS_PER_MONTH
    path = {a for hop in trace.path for a in hop} - set(trace.at)
    targets = {a for step in trace.steps for a in step.targets}
    return trace.model_copy(
        update={
            "steps": steps,
            "unpriced": sorted((path | targets | used | set(trace.at)) & unknown),
            "path_usd_per_month": sum((left.get(a, Decimal(0)) for a in path), Decimal(0)),
            "handler_usd_per_month": sum((left.get(a, Decimal(0)) for a in trace.at), Decimal(0)),
            "usd_per_month": total,
            "usd_per_million": total / Decimal(repr(monthly)) * 1_000_000 if monthly > 0 else None,
        }
    )
