"""Pricing the same system many times with one thing changed at a time.

:class:`Meter` measures a system: what it costs per resource and component, and how full each
limit is. Consecutive systems differ in a few resources, so the priced parts of the others are
kept: a resource's own price reads nothing but the resource, its placement and its usage.

All sums are exact. Money is added with enough digits that nothing is rounded, so differences
between two measures add up to the last digit.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Context, Decimal
from typing import Final

from stackweight.estimate.memo import PricingMemo
from stackweight.estimate.model import Estimate, LineItem, ResourceState
from stackweight.graph.build import StackGraph
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.drivers import resolve_peak_factor
from stackweight.load.engine import LoadResult
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.steady import LimitUse

__all__ = [
    "EXACT",
    "Line",
    "LineKey",
    "Meter",
    "State",
    "costs_differ",
    "limits_differ",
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
        resources: The graph's resources, those of services and derived nodes included.
        limits: How full each limit is, by address and limit.
        load: The whole load result.
        peak: Peak load as a multiple of average.
        coverage: Share of the resources that have a price.
        snapshots: The price list used per provider.
    """

    total: Decimal
    costs: dict[str, Decimal]
    lines: dict[LineKey, Line]
    unpriced: dict[str, str]
    resources: Mapping[str, Resource] = field(default_factory=dict)
    limits: dict[tuple[str, str], LimitUse] = field(default_factory=dict)
    load: LoadResult | None = None
    peak: float = 1.0
    coverage: float = 1.0
    snapshots: Mapping[str, str] = field(default_factory=dict)


def _component(item: LineItem) -> str:
    """Name a part of the cost so the same part of another version gets the same name."""
    return item.rule_id or item.component_id


def state_of(
    evaluation: Evaluation, peak: float = 1.0, resources: Mapping[str, Resource] | None = None
) -> State:
    """Return the state an evaluation describes."""
    return _state(evaluation.estimate, evaluation.load, peak, resources or {})


def _state(
    estimate: Estimate, load: LoadResult | None, peak: float, resources: Mapping[str, Resource]
) -> State:
    costs: dict[str, Decimal] = {}
    lines: dict[LineKey, Line] = {}
    unpriced: dict[str, str] = {
        address: estimate.resource_reasons.get(address, "")
        for address, state in estimate.resource_states.items()
        if state is ResourceState.UNPRICED
    }
    for item in estimate.line_items:
        if item.monthly_usd is None:
            unpriced.setdefault(item.address, item.reason or "")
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
        resources=resources,
        limits={(u.address, u.limit): u for u in load.limits} if load is not None else {},
        load=load,
        peak=peak,
        coverage=estimate.coverage.score,
        snapshots=dict(estimate.snapshot_ids),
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
        if scenario.pricing != self._pricing or scenario.toggles:
            self._graph = None
        self._pricing = scenario.pricing
        found = self.evaluator.measure(
            stack, scenario, definitions, memo_for=self._memo_for if self._keep else None
        )
        peak = (
            resolve_peak_factor(definitions, scenario.load_inputs)
            if definitions is not None
            else 1.0
        )
        return _state(found.estimate, found.load, peak, found.graph.resources)

    def _memo_for(self, graph: StackGraph) -> PricingMemo:
        """Drop what the new graph changed and return the rest."""
        old, self._graph = self._graph, graph
        kept, self._memo = self._memo, PricingMemo()
        if old is None:
            return self._memo
        changed = {
            a
            for a in old.resources.keys() | graph.resources.keys()
            if old.resources.get(a) != graph.resources.get(a)
        }
        # A derived node's cost may be carried by its parent, so it goes with the parent.
        stale = changed | {
            a
            for g in (old, graph)
            for a, r in g.resources.items()
            if r.derived_from is not None and r.derived_from in changed
        }
        memo = self._memo
        memo.resources = {k: v for k, v in kept.resources.items() if k[0] not in stale}
        memo.hidden = {k: v for k, v in kept.hidden.items() if k[1][0] not in stale}
        if _places(old) == _places(graph):
            # Where a flow crosses zones depends on its ends and on the zones in use.
            memo.region_zones = kept.region_zones
            memo.flow_decisions = {
                k: v for k, v in kept.flow_decisions.items() if stale.isdisjoint(k[1:4])
            }
            memo.flow_sources = {a: v for a, v in kept.flow_sources.items() if a not in stale}
        return memo


def _places(graph: StackGraph) -> set[tuple[str, str]]:
    """Return every region and zone in use."""
    return {
        (repr(r.placement.region.value), repr(r.placement.zone.value))
        for r in graph.resources.values()
        if r.mode != "data"
    }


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
