"""Put the parts of an action back together in what a load evaluation shows.

The load model follows one action per group that handles its requests
(:mod:`stackweight.load.parts`). Whoever reads the result knows the action, so every figure that
is kept by action is added up again here, and the request says which way how many went.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from typing import TYPE_CHECKING, Final

from stackweight.load.capacity import Utilisation
from stackweight.load.division import DivisionMatrix
from stackweight.load.parts import STANDBY, Part, owner_of
from stackweight.load.requests import (
    HandOffTrace,
    HopShare,
    RequestTrace,
    RouteRule,
    RouteTrace,
    StepTrace,
)
from stackweight.load.routing import DemandFigure, RoutingResult, Unserved
from stackweight.load.trace import TraceNode
from stackweight.units import SECONDS_PER_MONTH

if TYPE_CHECKING:
    from stackweight.load.definitions import CompiledDefinitions
    from stackweight.load.engine import LoadResult

__all__ = ["hop_shares", "joined_load"]

_RATE: Final = re.compile(r"^action (\S+) rate$")


def _by_action(values: Mapping[str, float]) -> dict[str, float]:
    out: dict[str, float] = {}
    for name, value in values.items():
        owner = owner_of(name)
        out[owner] = out.get(owner, 0.0) + value
    return out


def _figures(values: Mapping[tuple[str, str], DemandFigure]) -> dict[tuple[str, str], DemandFigure]:
    return {
        key: figure.model_copy(update={"by_action": _by_action(figure.by_action)})
        for key, figure in values.items()
    }


def _routing(routing: RoutingResult) -> RoutingResult:
    unserved: dict[tuple[str, str, str, str], Unserved] = {}
    for lost in routing.unserved:
        owner = owner_of(lost.action)
        key = (lost.operation, owner, lost.reason, lost.target)
        known = unserved.get(key)
        more = known.per_s_avg if known is not None else 0.0
        first = known or lost.model_copy(update={"action": owner})
        unserved[key] = first.model_copy(update={"per_s_avg": more + lost.per_s_avg})
    return routing.model_copy(
        update={
            "demand": _figures(routing.demand),
            "op_rates": {k: _by_action(v) for k, v in routing.op_rates.items()},
            "busy_ms": {k: _by_action(v) for k, v in routing.busy_ms.items()},
            "flow_bytes": {k: _by_action(v) for k, v in routing.flow_bytes.items()},
            "hops": [
                h.model_copy(update={"by_action": _by_action(h.by_action)}) for h in routing.hops
            ],
            "unserved": list(unserved.values()),
        }
    )


def _division(division: DivisionMatrix) -> DivisionMatrix:
    rows: dict[str, list[int]] = {}
    for i, name in enumerate(division.actions):
        rows.setdefault(owner_of(name), []).append(i)
    names = sorted(rows)
    columns = range(len(division.resources))
    usd = division.usd_per_month
    return division.model_copy(
        update={
            "actions": names,
            "ops_per_s": [
                [sum(division.ops_per_s[i][j] for i in rows[n]) for j in columns] for n in names
            ],
            "usd_per_month": [
                [sum((usd[i][j] for i in rows[n]), Decimal(0)) for j in columns] for n in names
            ]
            if usd is not None
            else None,
        }
    )


def _sum(values: Iterable[Decimal | None]) -> Decimal | None:
    known = [v for v in values if v is not None]
    return sum(known, Decimal(0)) if known else None


def _united(lists: Iterable[Sequence[str]]) -> list[str]:
    return list(dict.fromkeys(a for one in lists for a in one))


def _steps(traces: Sequence[RequestTrace]) -> list[StepTrace]:
    """Add up the same step of every part; they differ in where and how often it runs."""
    longest = max(traces, key=lambda t: len(t.steps))
    out: list[StepTrace] = []
    for n, first in enumerate(longest.steps):
        same = [t.steps[n] for t in traces if len(t.steps) > n]
        out.append(
            first.model_copy(
                update={
                    "target": " or ".join(_united([[s.target] for s in same])),
                    "targets": _united(s.targets for s in same),
                    "per_s_avg": sum(s.per_s_avg for s in same),
                    "usd_per_month": _sum(s.usd_per_month for s in same),
                }
            )
        )
    return out


def _route(part: Part, trace: RequestTrace) -> RouteTrace:
    return RouteTrace(
        at=trace.at,
        path=trace.path,
        share=part.share,
        per_s_avg=trace.per_s_avg if part.share > STANDBY else 0.0,
        rules=[RouteRule(source=source, label=label) for source, label in part.rules],
        is_copy=part.mirror,
        standby=part.share <= STANDBY and not part.mirror,
        answered=part.answered or None,
        missing=part.missing or None,
        usd_per_month=trace.usd_per_month,
    )


def _request(name: str, traces: Sequence[RequestTrace], parts: Mapping[str, Part]) -> RequestTrace:
    mine = [parts[t.action] for t in traces]
    routes = [_route(p, t) for p, t in zip(mine, traces, strict=True)]
    if len(traces) == 1:
        return traces[0].model_copy(update={"action": name, "routes": routes})
    asked = [t for t, p in zip(traces, mine, strict=True) if not p.mirror]
    rate = sum(t.per_s_avg for t in asked)
    weights = [t.per_s_avg / rate if rate > 0 else 1 / len(asked) for t in asked]

    def average(figure: str) -> float:
        return sum(w * float(getattr(t, figure)) for w, t in zip(weights, asked, strict=True))

    longest = max(asked, key=lambda t: len(t.path))
    usd = _sum(t.usd_per_month for t in traces)
    monthly = rate * SECONDS_PER_MONTH
    return longest.model_copy(
        update={
            "action": name,
            "per_s_avg": rate,
            "path": [
                _united(t.path[n] for t in asked if len(t.path) > n)
                for n in range(len(longest.path))
            ],
            "at": sorted(_united(t.at for t in asked)),
            "handler_ms": average("handler_ms"),
            "compute_ms": average("compute_ms"),
            "pulled_bytes": average("pulled_bytes"),
            "pushed_bytes": average("pushed_bytes"),
            "steps": _steps(traces),
            "path_usd_per_month": _sum(t.path_usd_per_month for t in traces),
            "handler_usd_per_month": _sum(t.handler_usd_per_month for t in traces),
            "usd_per_month": usd,
            "usd_per_million": usd / Decimal(repr(monthly)) * 1_000_000
            if usd is not None and monthly > 0
            else None,
            "unpriced": sorted(_united(t.unpriced for t in traces)),
            "routes": routes,
        }
    )


def _requests(traces: Sequence[RequestTrace], parts: Mapping[str, Part]) -> list[RequestTrace]:
    groups: dict[str, list[RequestTrace]] = {}
    for trace in traces:
        groups.setdefault(owner_of(trace.action), []).append(trace)
    return [
        _request(name, found, parts) if found[0].action in parts else found[0]
        for name, found in groups.items()
    ]


def _handoffs(handoffs: Sequence[HandOffTrace]) -> list[HandOffTrace]:
    """Join what the parts of an action hand over; each run of any part hands over the same."""
    out: dict[tuple[str, str, tuple[str, ...], tuple[str, ...], str], HandOffTrace] = {}
    for handoff in handoffs:
        owner = owner_of(handoff.source)
        key = (owner, handoff.target, tuple(handoff.through), tuple(handoff.way), handoff.reason)
        known = out.get(key)
        if known is None:
            out[key] = handoff.model_copy(update={"source": owner})
        else:
            total = known.per_s_avg + handoff.per_s_avg
            out[key] = known.model_copy(update={"per_s_avg": total})
    return list(out.values())


def _trace(load: LoadResult, parts: Mapping[str, Part]) -> dict[str, TraceNode]:
    """Name the parts by the group they go to where the derivations of figures mention them."""
    said = {
        r.action: f"{owner_of(r.action)} to {r.at[0] if r.at else parts[r.action].missing}"
        for r in load.requests
        if r.action in parts and owner_of(r.action) != r.action
    }
    if not said:
        return load.trace
    # A part's own rate is no action's: the sum of them is added below, under the action's name.
    named = re.compile("|".join(rf"(?:^action )?{re.escape(name)}(?!\d)" for name in said))

    def text(value: str) -> str:
        return named.sub(lambda found: said[found.group().removeprefix("action ")], value)

    out = {
        key: node.model_copy(
            update={
                "label": text(node.label),
                "expression": text(node.expression) if node.expression is not None else None,
            }
        )
        if "@" in node.label or "@" in (node.expression or "")
        else node
        for key, node in load.trace.items()
    }
    rates: dict[str, list[TraceNode]] = {}
    for node in load.trace.values():
        name = _RATE.match(node.label)
        if name is not None and name[1] in said and not parts[name[1]].mirror:
            rates.setdefault(owner_of(name[1]), []).append(node)
    for action, nodes in rates.items():
        out[f"{action} rate"] = TraceNode(
            id=f"{action} rate",
            label=f"action {action} rate",
            value=sum(node.value or 0.0 for node in nodes),
            unit=nodes[0].unit,
            expression=" + ".join(said[m[1]] for n in nodes if (m := _RATE.match(n.label))),
            children=list(dict.fromkeys(c for node in nodes for c in node.children)),
        )
    return out


def _utilisation(rows: Sequence[Utilisation]) -> list[Utilisation]:
    return [
        row.model_copy(
            update={
                "demand": row.demand.model_copy(
                    update={"by_action": _by_action(row.demand.by_action)}
                )
            }
        )
        for row in rows
    ]


def hop_shares(defs: CompiledDefinitions) -> list[HopShare]:
    """Return the shares that relations took from the code's rules."""
    return [
        HopShare(relation=index, hop=hop, source=found.source, shares=dict(found.weights))
        for (index, hop), found in sorted(defs.fit.weights.items())
    ]


def joined_load(load: LoadResult, defs: CompiledDefinitions) -> LoadResult:
    """Return ``load`` by the actions of the definition, not by their parts."""
    if not defs.parts:
        return load
    return load.model_copy(
        update={
            "routing": _routing(load.routing),
            "utilisation": _utilisation(load.utilisation),
            "division": _division(load.division),
            "trace": _trace(load, defs.parts),
            "requests": _requests(load.requests, defs.parts),
            "handoffs": _handoffs(load.handoffs),
            "diagnostics": list(
                {(d.level, d.path, d.message): d for d in load.diagnostics}.values()
            ),
        }
    )
