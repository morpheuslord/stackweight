"""Walking from an action to everything it sets off; see :mod:`stackweight.history.flow`."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Final

from stackweight.graph.distance import round_trip
from stackweight.history.words import number
from stackweight.load.division import counted
from stackweight.load.engine import LoadResult
from stackweight.load.requests import HandOffTrace, RequestTrace, StepTrace
from stackweight.scenario.evaluator import Evaluation

__all__ = ["MOST_HOPS", "Node", "Walker", "ops_by_action"]

_ROUNDING: Final = Decimal("0.000001")
MOST_HOPS: Final = 300
"""Hops shown at most. Chains that split and meet again can have more ways than people read."""

_DOES: Final[Mapping[str, str]] = {
    "cache_read": "reads {receive} from it",
    "cache_write": "writes {send} to it",
    "db_read": "reads {receive} from it",
    "db_write": "writes {send} to it",
    "object_get": "fetches a file of {receive}",
    "object_put": "stores a file of {send}",
    "queue_message": "sends a message of {send}",
    "push_notification": "sends a notification of {send}",
    "function": "runs it and gets {receive} back",
    "call": "calls it and gets {receive} back",
    "scan": "searches {scan}",
}


def _size(amount: float) -> str:
    for unit, factor in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if amount >= factor:
            return f"{amount / factor:,.1f}".removesuffix(".0") + f" {unit}"
    return f"{number(amount)} B"


def _group(addresses: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(addresses))


@dataclass(slots=True)
class Node:
    """A hop while the flow is put together."""

    parent: Node | None
    action: str
    addresses: tuple[str, ...]
    calls: float
    detail: str
    waits: bool
    adds_ms: float | None = None
    crossing: tuple[tuple[str, str], tuple[str, str]] | None = None
    moved: float = 0.0
    costs: dict[str, Decimal] = field(default_factory=dict)
    ways: dict[str, Decimal] = field(default_factory=dict)
    """For a crossing, dollars of the lines that price it, by the address they are on."""

    level: int = 0
    """How deep the hop is, from 0."""

    def __post_init__(self) -> None:
        """Count the depth once; a long chain would be walked again for every hop."""
        self.level = 0 if self.parent is None else self.parent.level + 1


class Walker:
    """Follows one action and what it hands on."""

    def __init__(self, evaluation: Evaluation, load: LoadResult, first: float = 0.0) -> None:
        """Read what each action costs and does.

        Args:
            evaluation: The evaluation.
            load: Its load.
            first: How often the first action happens, a second, at average load.
        """
        self.first = first
        self.load = load
        self.rates = rates(load)
        self.requests = {r.action: r for r in load.requests}
        self.handoffs: dict[str, list[HandOffTrace]] = defaultdict(list)
        for h in load.handoffs:
            self.handoffs[h.source].append(h)
        self.rows: dict[str, dict[str, Decimal]] = {}
        costs = load.division.usd_per_month or []
        for action, row in zip(load.division.actions, costs, strict=False):
            pairs = zip(load.division.resources, row, strict=True)
            self.rows[action] = {a: usd for a, usd in pairs if usd}
        self.ops = ops_by_action(load)
        self.nodes: list[Node] = []
        self.flow_lines = [
            i for i in evaluation.estimate.line_items if i.flow is not None and i.monthly_usd
        ]
        self.cut = False

    def walk(self, action: str, calls: float, parent: Node | None, waits: bool, *,
             carrier: Node | None = None, way_ms: float | None = None) -> None:  # fmt: skip
        """Add ``action``'s hops.

        Args:
            action: The action.
            calls: How often it runs for one event of the first action.
            parent: The hop that set it off.
            waits: Whether whoever started the first action waits for it.
            carrier: What the work came through; it gets what taking the work costs.
            way_ms: Time on the way from there, when that is another region.
        """
        part = self.part_of(action, calls)
        left = {a: usd * part for a, usd in self.rows.get(action, {}).items()}
        request = self.requests.get(action)
        if request is None:
            self._bare(action, calls, parent, waits, left)
            return
        shares = {id(s): self._step_costs(action, request, s, left) for s in request.steps}
        for costs in shares.values():
            for address, usd in costs.items():
                left[address] -= usd
        if carrier is not None:
            take(left, carrier.addresses, carrier.costs)
        for hop in request.path:
            node = self._add(parent, action, hop, calls, "passes through it", waits)
            take(left, node.addresses, node.costs)
            parent = node
        work = request.compute_ms
        said = f"works {number(work)} ms on it" if work else "handles it"
        handler = self._add(parent, action, request.at, calls, said, waits, work or None, way_ms,
                            moved=request.body_bytes + request.reply_bytes)  # fmt: skip
        take(left, handler.addresses, handler.costs)
        puts: dict[str, Node] = {}
        for step in request.steps:
            if step.do == "compute" and set(step.targets) <= set(handler.addresses):
                handler.costs.update(shares[id(step)])
                continue
            each = calls * step.share * step.times
            alone = step.time_ms - step.distance_ms
            said = f"works {number(step.time_ms)} ms on it" if step.do == "compute" else _said(step)
            node = self._add(
                handler, action, step.targets or [step.target], each, said, waits, alone,
                step.distance_ms, moved=step.send_bytes + step.receive_bytes,
                measured="wait" not in step.assumed,
            )  # fmt: skip
            node.costs.update(shares[id(step)])
            if step.do == "compute":  # work is no call, so no part of the cost is set apart for it
                take(left, node.addresses, node.costs)
            puts |= dict.fromkeys(node.addresses, node)
        self._hand_over(action, calls, handler, puts, left, waits)
        self._rest(action, calls, handler, left, waits)

    def _bare(self, action: str, calls: float, parent: Node | None, waits: bool,
              left: dict[str, Decimal]) -> None:  # fmt: skip
        """Add the hops of an action given as a list of operations, in the order they route."""
        rate = self.rates.get(action, 0.0)
        ops = self.ops.get(action, {})
        came: dict[str, str] = {}
        for hop in self.load.routing.hops:
            if hop.by_action.get(action) and counted(hop.operation):
                came.setdefault(hop.target, hop.source)
        made: dict[str, Node] = {}

        def node_for(address: str, on_way: frozenset[str]) -> Node | None:
            if address not in ops or address in on_way:
                return parent
            if address not in made:
                above = node_for(came.get(address, ""), on_way | {address})
                each = calls * ops[address] / rate if rate else 0.0
                made[address] = self._add(above, action, [address], each, "uses it", waits)
                take(left, (address,), made[address].costs)
            return made[address]

        for address in sorted(ops):
            node_for(address, frozenset())
        top = next(iter(made.values()), None)
        if top is None:  # work that calls nothing, only computes
            at = sorted(a for (a, _), who in self.load.routing.op_rates.items() if who.get(action))
            top = self._add(parent, action, at, calls, "works on it", waits)
            take(left, top.addresses, top.costs)
        self._hand_over(action, calls, top, made, left, waits)
        self._rest(action, calls, top, left, waits)

    def _step_costs(self, action: str, request: RequestTrace, step: StepTrace,
                    row: Mapping[str, Decimal]) -> dict[str, Decimal]:  # fmt: skip
        """Return the step's part of the action's cost on each address it uses."""
        if not counted(step.operation):
            return {}
        out: dict[str, Decimal] = {}
        by_caller = self.load.routing.op_rates
        for address in step.targets:
            mine = by_caller.get((address, step.operation), {}).get(action, 0.0)
            every = self.ops.get(action, {}).get(address, 0.0)
            same = sum(
                s.per_s_avg
                for s in request.steps
                if s.operation == step.operation and address in s.targets
            )
            if every > 0 and same > 0 and address in row:
                share = Decimal(repr(mine / every * step.per_s_avg / same))
                out[address] = row[address] * share
        return out

    def _hand_over(self, action: str, calls: float, handler: Node, puts: Mapping[str, Node],
                   left: dict[str, Decimal], waits: bool) -> None:  # fmt: skip
        """Follow the work the action hands to others."""
        for h in self.handoffs.get(action, []):
            passed = [a for a in h.way if a not in h.through]
            parent = next((puts[a] for a in (*passed, *h.through) if a in puts), handler)
            carrier: Node | None = parent if set(h.through) & set(parent.addresses) else None
            size = f"a message of {_size(h.message_bytes)}"
            size += " (size assumed)" if h.message_assumed else ""
            each = calls * h.times * h.share
            awaited = waits and h.waits
            for stop in [*[[a] for a in passed], h.through]:
                if stop and not set(stop) & set(parent.addresses):
                    parent = carrier = self._add(
                        parent, action, stop, each, f"carries {size}", awaited,
                        moved=h.message_bytes,
                    )  # fmt: skip
                    take(left, parent.addresses, parent.costs)
            if len(self.nodes) >= MOST_HOPS:
                self.cut = True
                return
            self.walk(
                h.target, calls * h.runs, parent, awaited, carrier=carrier, way_ms=h.distance_ms
            )

    def part_of(self, action: str, calls: float) -> Decimal:
        """Return the part of an action's runs that the first action causes this way."""
        rate = self.rates.get(action, 0.0)
        return Decimal(repr(min(1.0, calls * self.first / rate))) if rate else Decimal(0)

    def _rest(self, action: str, calls: float, parent: Node, left: dict[str, Decimal],
              waits: bool) -> None:  # fmt: skip
        """Add what the action uses on the way without a step naming it, such as a gateway."""
        rate = self.rates.get(action, 0.0)
        for address in list(left):
            if abs(left[address]) < _ROUNDING:  # what dividing among the steps left over
                take(left, (address,), parent.costs)
                continue
            ops = self.ops.get(action, {}).get(address, 0.0)
            each = calls * ops / rate if rate else 0.0
            node = self._add(parent, action, [address], each, "is on the way", waits)
            take(left, node.addresses, node.costs)

    def _add(self, parent: Node | None, action: str, addresses: Sequence[str], calls: float,
             detail: str, waits: bool, adds_ms: float | None = None,
             way_ms: float | None = None, *, moved: float = 0.0,
             measured: bool = False) -> Node:  # fmt: skip
        """Add a hop, and the crossing before it when it is somewhere else."""
        group = _group(addresses)
        places = self.load.places
        here = next((places[a] for a in (parent.addresses if parent else ()) if a in places), None)
        there = next((places[a] for a in group if a in places), None)
        if here is not None and there is not None and here != there and parent is not None:
            trip = round_trip(here, there)
            said, ms = "the time on the way is not known", None
            if trip is not None:
                said, ms = trip.reason, trip.ms
                if measured:
                    said = "the wait that was measured has it in it"
                    ms = 0.0
                elif way_ms:
                    ms = way_ms
            parent = Node(parent, action, (), calls, said, waits, ms, (here, there), moved)
            self.nodes.append(parent)
        node = Node(parent, action, group, calls, detail, waits, adds_ms)
        self.nodes.append(node)
        return node

    def price_crossings(self) -> None:
        """Move what the traffic between two places costs from its ends to the crossing."""
        crossings = [n for n in self.nodes if n.crossing is not None and n.parent is not None]
        after = {id(n.parent): n for n in self.nodes if n.parent is not None and n.parent.crossing}
        pairs: dict[tuple[str, str, str], list[tuple[Node, Node, Node]]] = defaultdict(list)
        for crossing in crossings:
            here, there = crossing.parent, after.get(id(crossing))
            if here is None or there is None:
                continue
            for a in here.addresses:
                for b in there.addresses:
                    for one, two in ((a, b), (b, a)):
                        pairs[one, two, crossing.action].append((crossing, here, there))
        for item in self.flow_lines:
            if item.flow is None or item.monthly_usd is None:
                continue
            for action in self.rows:
                ways = pairs.get((item.flow.source, item.flow.target, action), [])
                weight = sum(c.moved * c.calls for c, _, _ in ways)
                every = sum(self.ops.get(a, {}).get(item.address, 0.0) for a in self.ops)
                mine = self.ops.get(action, {}).get(item.address, 0.0)
                if weight <= 0 or every <= 0:
                    continue
                sent = self.load.routing.flow_bytes.get((item.flow.source, item.flow.target), {})
                if (moved := sum(sent.values())) > 0:
                    mine, every = sent.get(action, 0.0), moved
                usd = item.monthly_usd * Decimal(repr(mine / every))
                for crossing, here, there in ways:
                    end = next((n for n in (here, there) if item.address in n.costs), None)
                    if end is None:
                        continue
                    share = usd * self.part_of(action, crossing.calls)
                    share *= Decimal(repr(crossing.moved * crossing.calls / weight))
                    part = min(share, end.costs[item.address])
                    end.costs[item.address] -= part
                    old = crossing.ways.get(item.address, Decimal(0))
                    crossing.ways[item.address] = old + part


def take(left: dict[str, Decimal], addresses: Iterable[str], into: dict[str, Decimal]) -> None:
    for address in addresses:
        usd = left.pop(address, None)
        if usd is not None:
            into[address] = into.get(address, Decimal(0)) + usd


def _said(step: StepTrace) -> str:
    sizes = {
        "send": _size(step.send_bytes),
        "receive": _size(step.receive_bytes),
        "scan": _size(step.scan_bytes),
    }
    text = _DOES.get(step.do, "uses it").format(**sizes)
    if step.label:
        text = f"{step.label}: {text}"
    return (
        f"{text} (size assumed)"
        if "size" in step.assumed and "{" in _DOES.get(step.do, "")
        else text
    )


def rates(load: LoadResult) -> dict[str, float]:
    listed = {x.action: x.per_s for x in load.latency if x.load == "average"}
    return listed | {r.action: r.per_s_avg for r in load.requests}


def ops_by_action(load: LoadResult) -> dict[str, dict[str, float]]:
    """Return the calls a second each action causes on each address, at average load."""
    out: dict[str, dict[str, float]] = defaultdict(dict)
    for i, action in enumerate(load.division.actions):
        for address, ops in zip(load.division.resources, load.division.ops_per_s[i], strict=True):
            if ops:
                out[action][address] = ops
    return dict(out)
