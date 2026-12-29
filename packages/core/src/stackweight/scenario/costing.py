"""Pricing simulated runs with the estimate engine (:mod:`stackweight.timeline.cost`)."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from decimal import Decimal

from stackweight.catalog import Catalog
from stackweight.estimate.derived import UsageContext
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.memo import PricingMemo
from stackweight.estimate.model import Estimate, UsageMap
from stackweight.graph.build import StackGraph
from stackweight.load.capacity import Utilisation
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.division import usage_from_load, with_definition_usage
from stackweight.load.routing import Router
from stackweight.load.trace import TraceStore
from stackweight.load.upsize import ClassSuggestion
from stackweight.scenario.model import Scenario
from stackweight.timeline.cost import (
    Averages,
    averages_of,
    cost_series,
    merged_usage,
    monthly_of,
    with_counts,
)
from stackweight.timeline.model import LoadModel
from stackweight.timeline.play import CapacityCost, hourly_shape
from stackweight.timeline.profiles import Curve
from stackweight.timeline.result import CostSeries
from stackweight.timeline.simulate import Run
from stackweight.units import SECONDS_PER_MONTH

__all__ = ["RunCosting", "with_requests"]

_TARGET = 0.8

type Merge = Callable[[UsageMap], UsageMap]
type Suggest = Callable[[str, Sequence[Utilisation], float], ClassSuggestion]


class RunCosting:
    """Prices the runs of one evaluation.

    Args:
        catalog: For the usage figures the load gives.
        engine: The estimate engine.
        graph: The scenario's graph.
        definitions: The compiled definitions.
        scenario: Its discounts and switched-off resources are kept.
        excluded: Addresses switched off.
        merge: Adds the usage entered by hand to usage from the load.
        context: How usage is derived.
        steady: The estimate without a profile.
        utils: Utilisation at average load, for class suggestions.
        suggest: Finds a bigger class for a resource.
        memo: What the steady estimate priced; runs with other counts keep what does not
            depend on the graph.
    """

    def __init__(
        self,
        catalog: Catalog,
        engine: EstimateEngine,
        graph: StackGraph,
        definitions: CompiledDefinitions,
        scenario: Scenario,
        excluded: frozenset[str],
        merge: Merge,
        context: UsageContext,
        steady: Estimate,
        utils: Sequence[Utilisation],
        suggest: Suggest,
        memo: PricingMemo,
    ) -> None:
        """Keep what every run is priced with."""
        self._catalog = catalog
        self._engine = engine
        self._graph = graph
        self._defs = definitions
        self._scenario = scenario
        self._excluded = excluded
        self._merge = merge
        self._context = context
        self._steady = steady
        self._utils = utils
        self._suggest = suggest
        self._memo = memo
        self._memos: dict[str, PricingMemo] = {}

    def _estimate(self, averages: Averages, context: UsageContext) -> Estimate:
        trace = TraceStore()
        rates = {
            name: (rate, trace.add(name, rate, "events/s")) for name, rate in averages.rates.items()
        }
        for name in self._defs.rates:
            rates.setdefault(name, (0.0, trace.add(name, 0.0, "events/s")))
        graph = with_counts(self._graph, averages)
        routed = Router().route(self._defs, rates, graph, self._excluded, 1.0, trace)
        usage = with_definition_usage(
            usage_from_load(routed, graph, self._catalog, averages.taken), self._defs, graph
        )
        figures: UsageMap = {a: dict(k) for a, k in usage.items()}
        # Resources with the same attributes and figures are priced once over all runs.
        figured = repr((averages.counts, averages.tables, averages.nodes, averages.pods))
        memo = self._memos.setdefault(figured, self._memo.for_another_graph())
        return self._engine.estimate(
            graph,
            merged_usage(self._merge(figures), averages),
            self._scenario.pricing,
            routed.flows,
            self._excluded,
            memo=memo,
            context=with_requests(context, averages.rates),
        )

    def _total(self, estimate: Estimate, averages: Averages) -> Decimal:
        total = estimate.totals.total_usd
        for n, usd in monthly_of(estimate.line_items, averages).items():
            total += usd - (estimate.line_items[n].monthly_usd or Decimal(0))
        return total

    def series(self, model: LoadModel, run: Run, curve: Curve) -> CostSeries | None:
        """Return the cost over the profile, or None when nothing that costs money has a price."""
        averages = averages_of(model, run, self._graph)
        shape = hourly_shape(curve)
        context = replace(self._context, time_profile=shape, steady={}) if shape else self._context
        estimate = self._estimate(averages, context)
        items = estimate.line_items
        if not any(i.monthly_usd for i in items) and (
            not items or any(i.monthly_usd is None for i in items)
        ):
            return None  # what is free is not the price of the rest
        return cost_series(
            estimate.line_items,
            averages,
            steady=self._steady.totals.total_usd.quantize(Decimal("0.0001")),
            repeats=curve.repeats,
        )

    def capacity(
        self, model: LoadModel, run: Run, rates: Mapping[str, float], repeats: bool
    ) -> CapacityCost:
        """Return the monthly cost of the instances in ``run`` under the load ``rates``."""
        averages = averages_of(model, run, self._graph, None if repeats else 1)
        averages.rates = dict(rates)
        estimate = self._estimate(averages, self._context)
        priced = {
            i.address
            for i in estimate.line_items
            if i.monthly_usd is not None and i.category != "usage"
        }
        sizes = {**averages.counts, **averages.ratios, **averages.nodes}
        unpriced = {a: round(size, 6) for a, size in sizes.items() if a not in priced}
        return CapacityCost(self._total(estimate, averages), unpriced)

    def bigger_class(
        self, address: str, limit: str, times: float
    ) -> tuple[str, Decimal | None] | None:
        """Return the cheapest class with ``times`` the capacity and what it adds a month."""
        mine = [u for u in self._utils if u.address == address and u.capacity is not None]
        if limit != "queries":
            mine = [u for u in mine if u.dimension == limit]
        if not mine:
            return None
        asked: list[Utilisation] = []
        for util in mine:
            if util.capacity is None:
                continue
            needed = util.capacity.value * times * _TARGET
            demand = util.demand.model_copy(update={"per_s_peak": needed})
            asked.append(util.model_copy(update={"demand": demand, "util_peak": times * _TARGET}))
        found = self._suggest(address, asked, _TARGET).suggested
        return (found.instance_class, found.delta_usd) if found is not None else None


def with_requests(context: UsageContext, rates: Mapping[str, float]) -> UsageContext:
    """Return the context with the requests a month that the actions' average rates come to."""
    if not rates:
        return context
    return replace(context, requests_per_month=math.fsum(rates.values()) * SECONDS_PER_MONTH)
