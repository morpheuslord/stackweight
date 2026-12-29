"""One action followed through everything it sets off, over every deployment and cloud.

:func:`flow` reads a finished evaluation: the steps of the action, what carries the work it
hands over, and the actions that do that work, as deep as the chain goes. Each hop has how
often it happens, how full what it uses is, what the action costs there, the time it adds and
whether the user waits for it. The dollars of the hops add up to the action's part of the bill.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from stackweight.estimate.model import LineItem
from stackweight.history.capacity import label_for
from stackweight.history.flow_limits import Limits, stem
from stackweight.history.flow_walk import MOST_HOPS, Node, Walker
from stackweight.history.model import Limit, Money
from stackweight.history.system import live_stack
from stackweight.history.words import labels_of
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.drivers import LoadInputs
from stackweight.load.engine import LoadResult
from stackweight.load.requests import RequestTrace
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import ProviderName, Resource
from stackweight.scenario.evaluator import Evaluation
from stackweight.timeline.steady import ActionLatency

__all__ = ["MOST_HOPS", "Flow", "FlowHop", "FlowInput", "flow", "title_of"]


_CLOUDS: Final[Mapping[str, str]] = {"aws": "AWS", "azure": "Azure", "gcp": "Google Cloud"}


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class FlowInput(_Model):
    """One number of the load definition that says how often the action happens."""

    name: str
    title: str
    value: float
    default: float
    unit: str | None = None


class FlowHop(_Model):
    """One thing an action sets off, or one crossing between regions or clouds.

    Attributes:
        id: Unique in the flow.
        parent: The hop that set it off; None for the first.
        level: How deep it is, from 0.
        kind: ``resource`` or ``crossing``.
        action: The action it belongs to.
        address: The resource, the first of several like ones, or None for a crossing.
        addresses: All of them.
        label: Its short name.
        deployment: The deployment that declares it.
        provider: Its cloud.
        calls: How often it happens for one event of the action.
        per_s: How often a second, at the peak.
        detail: What is done, in a few words.
        used: Share of its fullest limit in use at the peak, by everything; 1 is full.
        own_used: The part of ``used`` this hop brings.
        limit: That limit.
        adds_ms: Time it takes: the wait of a step, the work of a handler, the way of a crossing.
        waits: Whether whoever started the action waits for it.
        usd: This hop's part of what it costs a month; None when that has no known price.
        fixed: Whether it costs the same however busy it is.
    """

    id: str
    parent: str | None
    level: int
    kind: Literal["resource", "crossing"]
    action: str
    address: str | None
    addresses: list[str] = []
    label: str
    deployment: str | None = None
    provider: ProviderName | None = None
    calls: float
    per_s: float
    detail: str
    used: float | None = None
    own_used: float | None = None
    limit: Limit | None = None
    adds_ms: float | None = None
    waits: bool
    usd: Money | None = None
    fixed: bool = False


class Flow(_Model):
    """One action, followed through every deployment and cloud it touches.

    Attributes:
        action: The action.
        title: Its name in words.
        actions: Every action of the load definition.
        scale: How many times today's rate it is worked out for.
        per_s: How often the action happens at the peak.
        inputs: The numbers of the definition that say how often it happens.
        hops: What it sets off, each after the hop that set it off.
        total_usd: What the hops cost together.
        calls_per_s: Everything it sets off together, a second, at the peak.
        waited_ms: How long whoever started it waits, when nothing queues.
        answer: How long its answers take at the peak, queues included; None when nobody waits, and
            at another rate than the definition's.
        over: Ids of the hops over their limit, the fullest first.
        unpriced: Labels of what has a part with no known price.
        notes: What to know about the figures.
    """

    action: str
    title: str
    actions: list[str]
    scale: float
    per_s: float
    inputs: list[FlowInput] = []
    hops: list[FlowHop]
    total_usd: Money
    calls_per_s: float
    waited_ms: float | None = None
    answer: ActionLatency | None = None
    over: list[str] = []
    unpriced: list[str] = []
    notes: list[str] = []


def title_of(name: str) -> str:
    """Return an action's or a driver's name in words."""
    return name.replace("_", " ").capitalize()


def _by_volume(item: LineItem) -> bool:
    """Whether a line grows with what goes through, instead of being there anyway."""
    return (
        item.category == "usage"
        or item.flow is not None
        or any(name.startswith("usage.") for name in item.input_sources)
    )


def _inputs(
    definitions: CompiledDefinitions, action: str, given: Mapping[str, float]
) -> list[FlowInput]:
    """Return the drivers that say how often an action happens."""
    expression = definitions.rates.get(action)
    names = sorted(expression.references) if expression is not None else []
    out = []
    for name in (n.removeprefix("drivers.") for n in names):
        driver = definitions.doc.drivers.get(name)
        if driver is None:
            continue
        unit = driver.unit or (f"per {driver.every}" if driver.every else None)
        if driver.per:
            unit = f"{driver.unit or 'times'} a {driver.every}"
            one = driver.per.removesuffix("s").replace("_", " ")
            if one not in name.replace("_", " "):
                unit = f"{unit} for each {one}"
        value = given.get(name, driver.value)
        out.append(
            FlowInput(name=name, title=title_of(name), value=value, default=driver.value, unit=unit)
        )
    return out


def flow(
    evaluation: Evaluation,
    action: str | None = None,
    scale: float = 1.0,
    *,
    stack: ParsedStack | None = None,
    definitions: CompiledDefinitions | None = None,
    inputs: LoadInputs | None = None,
) -> Flow:
    """Follow one action through everything it sets off.

    Args:
        evaluation: The evaluation, with a load.
        action: The action; without one, the one that sets off the most by itself.
        scale: How many times today's rate the action has. Limits and what is paid by volume
            follow it, what is paid by the hour does not. Evaluate again with other driver
            values for exact figures where prices have steps.
        stack: For the names of resources and of the deployments they are in.
        definitions: For ``inputs``.
        inputs: The driver values the evaluation was made with.

    Raises:
        ValueError: When there is no load, no such action, or the scale is not above zero.
    """
    load = evaluation.load
    if load is None:
        msg = "there is no load to follow: the evaluation has no load definition"
        raise ValueError(msg)
    if not 0 < scale <= 1_000_000:
        msg = "the scale must be above 0 and at most 1,000,000"
        raise ValueError(msg)
    walker = Walker(evaluation, load)
    names = list(dict.fromkeys([*walker.requests, *walker.rates, *load.division.actions]))
    chosen = action if action is not None else _first(load, names, walker)
    if chosen is None or chosen not in names:
        msg = (
            f"no action named {chosen!r}" if chosen is not None else "the definition has no action"
        )
        raise ValueError(msg)
    walker.first = walker.rates.get(chosen, 0.0)
    walker.walk(chosen, 1.0, None, waits=True)
    walker.price_crossings()
    resources = live_stack(stack).resources if stack is not None else []
    labels = labels_of(resources)
    declared = {r.address: r for r in resources}
    hops = _finish(evaluation, load, walker, scale, labels, declared)
    notes = _notes(walker, load, scale)
    request = walker.requests.get(chosen)
    unpriced = {i.address for i in evaluation.estimate.line_items if not i.priced}
    used = {a for n in walker.nodes for a in n.addresses}
    ranked = sorted(
        (h for h in hops if h.used is not None and h.used > 1), key=lambda h: -(h.used or 0)
    )
    return Flow(
        action=chosen,
        title=title_of(chosen),
        actions=names,
        scale=scale,
        per_s=walker.first * load.routing.peak_of(chosen) * scale,
        inputs=_inputs(definitions, chosen, inputs.driver_values if inputs is not None else {})
        if definitions is not None
        else [],
        hops=hops,
        total_usd=sum((h.usd for h in hops if h.usd is not None), Decimal(0)),
        calls_per_s=sum(h.per_s for h in hops if h.kind == "resource"),
        waited_ms=request.handler_ms if request is not None and not request.inside else None,
        answer=_answer(load, chosen, request) if scale == 1 else None,
        over=[h.id for h in ranked],
        unpriced=sorted({label_for(a, labels) for a in used & unpriced}),
        notes=notes,
    )


def _answer(load: LoadResult, action: str, request: RequestTrace | None) -> ActionLatency | None:
    if any(h.target == action for h in load.handoffs) or (request is not None and request.inside):
        return None
    found = (one for one in load.latency if one.action == action and one.load == "peak")
    return next(found, None)


def _first(load: LoadResult, names: Sequence[str], walker: Walker) -> str | None:
    fed = {h.target for h in load.handoffs}
    own = [n for n in names if n not in fed] or list(names)
    return max(own, key=lambda n: (walker.rates.get(n, 0.0), -names.index(n)), default=None)


def _notes(walker: Walker, load: LoadResult, scale: float) -> list[str]:
    notes = []
    if not walker.first:
        notes.append("Nothing starts this action, so it costs nothing and uses nothing.")
    if scale != 1:
        notes.append(
            "Worked out from today's figures: what is paid by volume follows the scale at "
            "today's price per unit."
        )
    if walker.cut:
        notes.append(f"Only the first {MOST_HOPS} hops are followed.")
    shown = {n.action for n in walker.nodes}
    for h in load.handoffs:
        if not h.written and h.source in shown and h.target in shown:
            notes.append(f"{title_of(h.target)} is started by the code: {h.reason}.")
    return notes


class _Prices:
    """What resources cost, and how much of that follows the volume."""

    def __init__(self, items: Iterable[LineItem], scale: float) -> None:
        self.volume: dict[str, Decimal] = defaultdict(Decimal)
        self.whole: dict[str, Decimal] = defaultdict(Decimal)
        self.unpriced: set[str] = set()
        self.scale = Decimal(repr(scale))
        for item in items:
            if item.monthly_usd is None:
                self.unpriced.add(item.address)
                continue
            self.whole[item.address] += item.monthly_usd
            if _by_volume(item):
                self.volume[item.address] += item.monthly_usd

    def of(self, node: Node) -> Decimal | None:
        """Return the hop's dollars at the scale, or None when nothing about them is known."""
        if not node.costs and not self.unpriced.isdisjoint(node.addresses):
            return None
        usd = Decimal(0)
        for address, part in node.costs.items():
            whole = self.whole[address]
            grows = part * self.volume[address] / whole if whole else Decimal(0)
            usd += part - grows + grows * self.scale
        return usd

    def fixed(self, node: Node) -> bool:
        """Whether the hop costs the same however busy it is."""
        return bool(node.costs) and all(self.volume[a] == 0 for a in node.costs)


def _finish(
    evaluation: Evaluation,
    load: LoadResult,
    walker: Walker,
    scale: float,
    labels: Mapping[str, str],
    declared: Mapping[str, Resource],
) -> list[FlowHop]:
    prices = _Prices(evaluation.estimate.line_items, scale)
    limits = Limits(load, labels)
    ids = {id(node): f"h{i + 1}" for i, node in enumerate(walker.nodes)}
    out: list[FlowHop] = []
    for node in walker.nodes:
        first = node.addresses[0] if node.addresses else None
        hop = FlowHop(
            id=ids[id(node)],
            parent=ids[id(node.parent)] if node.parent is not None else None,
            level=node.level,
            kind="resource",
            action=node.action,
            address=first,
            addresses=list(node.addresses),
            label="",
            calls=node.calls,
            per_s=node.calls * walker.first * load.routing.peak_of(walker.nodes[0].action) * scale,
            detail=node.detail,
            adds_ms=node.adds_ms,
            waits=node.waits,
        )
        if node.crossing is not None:
            here, there = node.crossing
            usd = sum(node.ways.values(), Decimal(0)) * prices.scale if node.ways else None
            label = f"{_place(here)} to {_place(there)}"
            out.append(hop.model_copy(update={"kind": "crossing", "label": label, "usd": usd}))
            continue
        if first is None:
            out.append(hop)
            continue
        part = float(walker.part_of(node.action, node.calls))
        full = limits.of(node.addresses, node.action, part, scale)
        resource = declared.get(first)
        out.append(
            hop.model_copy(
                update={
                    "label": label_for(first if len(node.addresses) == 1 else stem(first), labels),
                    "deployment": resource.deployment if resource is not None else None,
                    "provider": resource.provider if resource is not None else None,
                    "limit": full[0] if full is not None else None,
                    "used": full[1] if full is not None else None,
                    "own_used": full[2] if full is not None else None,
                    "usd": prices.of(node),
                    "fixed": prices.fixed(node),
                }
            )
        )
    return out


def _place(place: tuple[str, str]) -> str:
    return f"{_CLOUDS.get(place[0], place[0])} {place[1]}"
