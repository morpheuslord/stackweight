"""Pricing the same system many times with one thing changed at a time.

:class:`Meter` measures a system: what it costs per resource and component, and how full each
limit is. Consecutive systems differ in a few resources, so the priced parts of the others are
kept: a resource's own price reads nothing but the resource, its placement and its usage.

All sums are exact. Money is added with enough digits that nothing is rounded, so differences
between two measures add up to the last digit.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Context, Decimal
from functools import partial
from typing import Final

from stackweight.estimate.memo import PricingMemo
from stackweight.estimate.model import Estimate, LineItem, ResourceState
from stackweight.graph.build import StackGraph
from stackweight.kubernetes.states import CLUSTER
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.drivers import resolve_peak_factor
from stackweight.load.engine import LoadResult
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.scales import Scales
from stackweight.timeline.steady import LimitUse

__all__ = [
    "EXACT",
    "Line",
    "LineKey",
    "Meter",
    "State",
    "costs_differ",
    "limits_differ",
    "lost_prices",
    "minus",
    "moves_between",
    "state_of",
    "total",
]

EXACT: Final = Context(prec=400)
"""Digits for sums: far more than a cost has, so adding never rounds."""

ZERO: Final = Decimal(0)

type LineKey = tuple[str, str]
"""An address and one part of its cost."""


def minus(a: Decimal, b: Decimal) -> Decimal:
    """Subtract without rounding."""
    return EXACT.subtract(a, b)


def total(values: Iterable[Decimal]) -> Decimal:
    """Sum without rounding."""
    found = ZERO
    for value in values:
        found = EXACT.add(found, value)
    return found


@dataclass(frozen=True, slots=True)
class Line:
    """One part of a resource's cost, all its line items of that kind together."""

    usd: Decimal
    quantity: Decimal | None
    unit: str
    unit_price: Decimal | None
    label: str | None


@dataclass(slots=True)
class State:
    """What one system costs and holds.

    Attributes:
        total: The monthly total, as the estimate has it.
        costs: The cost per address; they add up to ``total`` exactly.
        lines: The same per address and component.
        unpriced: Addresses with a part that has no price, and why.
        partly: Those of ``unpriced`` whose code is priced; what they send or use is not.
        gaps: The parts without a price, and why.
        resources: The graph's resources, those of services and derived nodes included.
        limits: How full each limit is, by address and limit.
        load: The whole load result.
        peak: Peak load as a multiple of average.
        coverage: Share of the resources that have a price.
        left_out: Names of what the code asks for that is no resource, so nothing here holds it.
        snapshots: The price list used per provider.
        scaling: Works out how its parts scale, which only the first and the last system need.
    """

    total: Decimal
    costs: dict[str, Decimal]
    lines: dict[LineKey, Line]
    unpriced: dict[str, str]
    partly: frozenset[str] = frozenset()
    resources: Mapping[str, Resource] = field(default_factory=dict)
    limits: dict[tuple[str, str], LimitUse] = field(default_factory=dict)
    load: LoadResult | None = None
    peak: float = 1.0
    coverage: float = 1.0
    left_out: tuple[str, ...] = ()
    snapshots: Mapping[str, str] = field(default_factory=dict)
    gaps: dict[LineKey, str] = field(default_factory=dict)
    scaling: Callable[[], list[Scales]] = list


def lost_prices(before: State, after: State) -> dict[LineKey, str]:
    """Return the parts that had a price before and are still there without one, and why.

    What they cost now is not known. Their old cost leaving the total is not a saving.
    """
    return {k: why for k, why in after.gaps.items() if k in before.lines and k not in after.lines}


def _component(item: LineItem) -> str:
    """Name a part of the cost so the same part of another version gets the same name."""
    return item.rule_id or item.component_id


def state_of(
    evaluation: Evaluation, peak: float = 1.0, resources: Mapping[str, Resource] | None = None
) -> State:
    """Return the state an evaluation describes."""
    found = _state(evaluation.estimate, evaluation.load, peak, resources or {})
    found.scaling = lambda: evaluation.scaling
    return found


def _state(
    estimate: Estimate, load: LoadResult | None, peak: float, resources: Mapping[str, Resource]
) -> State:
    costs: dict[str, Decimal] = {}
    lines: dict[LineKey, Line] = {}
    gaps: dict[LineKey, str] = {}
    unpriced: dict[str, str] = {
        address: estimate.resource_reasons.get(address, "")
        for address, state in estimate.resource_states.items()
        if state is ResourceState.UNPRICED
    }
    bare = frozenset(unpriced)
    for item in estimate.line_items:
        if item.monthly_usd is None:
            unpriced.setdefault(item.address, item.reason or "")
            gaps.setdefault((item.address, _component(item)), item.reason or "")
            continue
        costs[item.address] = EXACT.add(costs.get(item.address, ZERO), item.monthly_usd)
        key = (item.address, _component(item))
        old = lines.get(key)
        if old is None:
            lines[key] = Line(
                item.monthly_usd, item.quantity, item.unit, item.unit_price_usd, item.label
            )
            continue
        quantity = (
            EXACT.add(old.quantity, item.quantity)
            if old.quantity is not None and item.quantity is not None
            else None
        )
        lines[key] = Line(
            EXACT.add(old.usd, item.monthly_usd),
            quantity,
            old.unit,
            old.unit_price if old.unit_price == item.unit_price_usd else None,
            old.label,
        )
    whole = estimate.totals.total_usd
    left = minus(whole, total(costs.values()))
    if left and costs:
        # The estimate's own sum keeps 28 digits; what that dropped goes to the largest cost.
        most = max(costs, key=lambda a: (abs(costs[a]), a))
        costs[most] = EXACT.add(costs[most], left)
    return State(
        total=whole,
        costs=costs,
        lines=lines,
        unpriced=unpriced,
        partly=frozenset(unpriced) - bare,
        resources=resources,
        limits={(u.address, u.limit): u for u in load.limits} if load is not None else {},
        load=load,
        peak=peak,
        coverage=estimate.coverage.score,
        left_out=tuple(x.name for x in estimate.coverage.left_out),
        snapshots=dict(estimate.snapshot_ids),
        gaps=gaps,
    )


class Meter:
    """Measures systems with one evaluator, keeping what did not change between them."""

    def __init__(self, evaluator: Evaluator, *, keep: bool = True) -> None:
        """Measure with ``evaluator``; ``keep`` reuses priced parts between measures."""
        self.evaluator = evaluator
        self.measured = 0
        self._keep = keep
        self._memo = PricingMemo()
        self._graph: StackGraph | None = None
        self._pricing: object = None

    def measure(
        self, stack: ParsedStack, scenario: Scenario, definitions: CompiledDefinitions | None
    ) -> State:
        """Return the state of ``stack`` under ``scenario`` and ``definitions``."""
        self.measured += 1
        if scenario.pricing != self._pricing:
            self._memo, self._graph = PricingMemo(), None
        self._pricing = scenario.pricing
        found = self.evaluator.measure(
            stack, scenario, definitions, memo_for=self._memo_for if self._keep else None
        )
        peak = (
            resolve_peak_factor(definitions, scenario.load_inputs)
            if definitions is not None
            else 1.0
        )
        state = _state(found.estimate, found.load, peak, found.graph.resources)
        state.scaling = partial(self.evaluator.scaling, found)
        return state

    def _memo_for(self, graph: StackGraph) -> PricingMemo:
        """Return the prices worked out so far that still hold for ``graph``.

        Prices by shape hold for any graph. What one resource costs by itself holds while the
        resource, its place and the parent that may carry its cost stay the same. Pods are fitted
        onto nodes together, so with a cluster nothing is kept per resource.
        """
        old, self._graph = self._graph, graph
        kept, self._memo = self._memo, self._memo.for_another_graph()
        if old is None or any(CLUSTER in r.attributes for r in graph.resources.values()):
            return self._memo
        same = {a for a, r in graph.resources.items() if _stands(a, r, old, graph)}
        same = {a for a in same if (p := graph.resources[a].derived_from) is None or p in same}
        self._memo.resources = {k: v for k, v in kept.resources.items() if k[0] in same}
        self._memo.hidden = {k: v for k, v in kept.hidden.items() if k[0] in same}
        return self._memo


def _stands(address: str, resource: Resource, old: StackGraph, new: StackGraph) -> bool:
    """Whether a resource and where it sits are the same in both graphs."""
    return (
        old.resources.get(address) == resource
        and old.region_of(address) == new.region_of(address)
        and old.zones_of(address) == new.zones_of(address)
    )


def moves_between(before: State, after: State) -> dict[str, Decimal]:
    """Return what each address's cost moved by, where it did."""
    out: dict[str, Decimal] = {}
    for address in before.costs.keys() | after.costs.keys():
        moved = minus(after.costs.get(address, ZERO), before.costs.get(address, ZERO))
        if moved:
            out[address] = moved
    return out


def costs_differ(a: State, b: State) -> bool:
    """Whether any cost moved, or something got or lost its price."""
    return bool(moves_between(a, b)) or a.unpriced.keys() != b.unpriced.keys()


def limits_differ(a: State, b: State) -> bool:
    """Whether any limit is fuller or emptier at peak."""
    if a.limits.keys() != b.limits.keys():
        return True
    return any(abs(u.use_peak - b.limits[k].use_peak) > 1e-9 for k, u in a.limits.items())
