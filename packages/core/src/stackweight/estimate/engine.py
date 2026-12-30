"""The estimate engine: line items with provenance, totals and coverage.

For each managed resource, in address order: an excluded resource gets state ``excluded``
and no line items; a derived node whose cost is carried by its parent is ``free``; a type
with no cost model is ``free`` when the catalog lists it as free and ``unpriced``
(``no_cost_model``) otherwise. Every other resource has each cost component priced by
:func:`~stackweight.estimate.components.price_component`. A resource is ``unpriced`` when any
component is and none costs anything, ``priced_with_assumptions`` when a priced component read
an assumed input, and ``priced`` otherwise. One with a charge that has a price and another that
has none counts as priced in part (:attr:`~stackweight.estimate.model.Coverage.partly_priced`).
Data sources are not resources that cost money and are left out.

Hidden-cost rules (:mod:`stackweight.estimate.hidden`) then add their line items. They do
not change resource states: a resource's state describes its own cost model. Plan fees
(:mod:`stackweight.estimate.account_charges`) add one line per account. Account-wide
tiers and free allowances (:mod:`stackweight.estimate.account`) are settled next. Commitments
(:mod:`stackweight.estimate.commitments`) and discounts (:mod:`stackweight.estimate.settle`)
follow as line items of their own; the range and the display-currency total come last.

The engine is pure and deterministic: the same inputs and price snapshot give the same
output, byte for byte, when serialised with sorted keys.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from operator import attrgetter
from typing import Any, Final

from stackweight.catalog import Catalog
from stackweight.catalog.activation import plain_value
from stackweight.catalog.expansions import cost_carrier
from stackweight.catalog.filters import cached_expression
from stackweight.catalog.schema import CostComponent, CostModel
from stackweight.estimate.account import (
    AccountCredit,
    AccountPricing,
    Allowances,
    allowances_for,
)
from stackweight.estimate.account_charges import account_charges
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.alternatives import alternatives
from stackweight.estimate.automatic import automatic_discounts
from stackweight.estimate.commitments import commitment_components
from stackweight.estimate.components import (
    ComponentRequest,
    Outcomes,
    PricedComponent,
    with_item,
)
from stackweight.estimate.coverage import compute_coverage, compute_totals
from stackweight.estimate.derived import CREDITS_KEY, UsageContext, derive_usage, node_credits
from stackweight.estimate.hidden import hidden_components, resource_hidden_components
from stackweight.estimate.inputs import (
    EstimateGraph,
    ResourceFacts,
    assumed_keys,
    input_sources,
    mark_assumed,
    usage_activation,
    with_resources,
)
from stackweight.estimate.machine import machine_spec
from stackweight.estimate.memo import PricedResource, PricingMemo, UsageKey, usage_key
from stackweight.estimate.model import (
    ZERO,
    Estimate,
    Flow,
    LineItem,
    ResourceState,
    UnpricedReason,
    UsageMap,
    WorkedOutCost,
    WorkedOutTotal,
)
from stackweight.estimate.own_prices import with_own_prices
from stackweight.estimate.settle import (
    cost_range,
    credit_components,
    discount_components,
    display_total,
    total_without,
)
from stackweight.estimate.storage_growth import grown_disks
from stackweight.estimate.usage_links import usage_links
from stackweight.estimate.worked_out import Finding, StackFacts, work_out
from stackweight.expr import ExpressionError
from stackweight.graph.outside import DECLARED_PRICE, OUTSIDE_TYPE
from stackweight.kubernetes.fitting import NODE_FEES, FitGraph, Fitted, Fitter, with_costs
from stackweight.kubernetes.flows import through_nodes
from stackweight.kubernetes.states import CLUSTER, COST_STATE
from stackweight.models.resource import NOT_SET, Resource
from stackweight.models.values import AttrValue, Source, Unknown
from stackweight.pricing.declared import DeclaredPrices
from stackweight.pricing.source import PriceSource
from stackweight.units import HOURS_PER_MONTH

__all__ = ["EstimateEngine"]

_PROGRESS_REPORTS = 50
"""Most pricing progress reports in one estimate."""
_NONE_ASSUMED: frozenset[str] = frozenset()
_NOTHING_APPLIES: Final = "none of its charges applies to what the code sets"


@dataclass(slots=True)
class _Bill:
    """The priced components in the order they are listed, and what they were priced with."""

    components: list[PricedComponent]
    usage: UsageMap
    assumed: dict[str, frozenset[str]]
    states: dict[str, ResourceState]
    reasons: dict[str, str]
    partly: list[str]
    """Resources of which one charge has a price and another has none."""
    allowances: Allowances
    plan_credits: list[AccountCredit]
    graph: EstimateGraph
    """The stack with its pods fitted onto nodes."""
    fitter: Fitter | None
    fitted: Fitted | None


@dataclass(frozen=True, slots=True)
class _Figures:
    """The usage a bill is worked out from.

    Attributes:
        given: What the load and the person gave.
        usage: What is priced, at each of :data:`~stackweight.estimate.worked_out.ENDS`.
        assumed: The usage keys that rest on an assumption, by address.
        found: The figures that were worked out.
    """

    given: UsageMap
    usage: Mapping[str, UsageMap]
    assumed: dict[str, frozenset[str]]
    found: Mapping[tuple[str, str], Finding]

    def at(self, end: str) -> tuple[UsageMap, UsageMap, dict[str, frozenset[str]]]:
        """Return the figures given, those to price at ``end``, and the assumed ones."""
        return self.given, dict(self.usage[end]), dict(self.assumed)


class EstimateEngine:
    """Prices a stack graph with a catalog and a price source.

    Args:
        catalog: Cost models, free types, expansions and hidden-cost rules.
        prices: Where prices come from.
    """

    def __init__(self, catalog: Catalog, prices: PriceSource) -> None:
        """Keep the collaborators; the engine holds no other state."""
        self._catalog = catalog
        self._prices: PriceSource = DeclaredPrices(prices)

    def estimate(
        self,
        graph: EstimateGraph,
        usage: UsageMap,
        adjustments: PricingAdjustments,
        flows: Sequence[Flow] = (),
        excluded: frozenset[str] = frozenset(),
        on_resource: Callable[[int, int], None] | None = None,
        memo: PricingMemo | None = None,
        context: UsageContext | None = None,
        *,
        offers: bool = True,
    ) -> Estimate:
        """Estimate the monthly cost of ``graph``.

        Args:
            graph: The stack graph (resources and placement).
            usage: Monthly usage figures per resource address.
            adjustments: The project's discounts, commitments, range and display currency.
            flows: Data flows from the load engine, for flow-scope hidden-cost rules.
            excluded: Addresses toggled off in the scenario.
            on_resource: Called with ``(resources priced, resources in all)`` before the
                first resource and every few resources after, for progress reports.
            memo: Parts priced by earlier estimates of the same graph, prices and excluded
                addresses (see :class:`~stackweight.estimate.memo.PricingMemo`); filled as
                parts are priced.
            context: Settings for the usage the engine derives before pricing (see
                :mod:`stackweight.estimate.derived`); the defaults when ``None``.
            offers: Look for cheaper plans and settings; ``alternatives`` is empty without.

        Returns:
            The estimate.
        """
        context = replace(context or UsageContext(), month_hours=adjustments.month_hours)
        memo = memo if memo is not None else PricingMemo()
        figures = self._figures(graph, usage, adjustments, flows, excluded, memo, context)

        def bill_at(end: str, report: Callable[[int, int], None] | None = None) -> _Bill:
            return self._bill(
                graph, figures.at(end), adjustments, flows, excluded, report, memo, context
            )

        bill = bill_at("mid", on_resource)
        components, worked_out = bill.components, None
        if figures.found:
            components, worked_out = _with_ends(
                bill, bill_at("low"), bill_at("high"), figures.found, adjustments
            )
        usage, assumed, graph = bill.usage, bill.assumed, bill.graph
        line_items = [pc.item for pc in components]

        def reprice(resource: Resource) -> list[LineItem]:
            mine = assumed.get(resource.address, _NONE_ASSUMED)
            hours = adjustments.month_hours
            whole = self._resource(resource, graph, usage, excluded, memo, mine, hours)
            found = with_own_prices(
                resource,
                graph.region_of(resource.address),
                whole,
                adjustments.own_prices,
                hours,
            )[2]
            hidden = resource_hidden_components(
                resource, graph, usage, self._catalog, self._prices, hours, memo
            )
            return [pc.item for pc in (*found, *hidden)]

        offered = (
            alternatives(
                graph, usage, line_items, self._catalog, self._prices, excluded, reprice, memo
            )
            if offers
            else []
        )
        totals = compute_totals(components)
        usd_range = cost_range(
            components, adjustments, bill.allowances, bill.plan_credits, worked_out
        )
        display = (
            display_total(totals.total_usd, usd_range, adjustments.display)
            if adjustments.display is not None
            else None
        )
        snapshot_ids = {
            pc.provider: pc.item.snapshot_id for pc in components if pc.item.snapshot_id is not None
        }
        clusters = (
            with_costs(bill.fitted.clusters, bill.fitter, _node_costs(line_items))
            if bill.fitted is not None and bill.fitter is not None
            else []
        )
        return Estimate(
            clusters=clusters,
            line_items=line_items,
            alternatives=offered,
            month=context.month,
            viewers=dict(context.viewers) if context.viewers else None,
            resource_states=bill.states,
            resource_reasons=bill.reasons,
            totals=totals,
            worked_out=worked_out,
            coverage=compute_coverage(bill.states, bill.reasons, line_items, graph.left_out),
            range_usd=usd_range,
            snapshot_ids=dict(sorted(snapshot_ids.items())),
            display=display,
        )

    def total(
        self,
        graph: EstimateGraph,
        usage: UsageMap,
        adjustments: PricingAdjustments,
        flows: Sequence[Flow],
        excluded: frozenset[str],
        memo: PricingMemo,
        context: UsageContext,
    ) -> tuple[Decimal | None, int]:
        """Return the monthly total :meth:`estimate` gives, and how many resources are unpriced.

        A sweep asks only for these at each point, so the offers, the range and the line items
        are left out. The total is ``None`` when nothing that costs money has a price.
        """
        context = replace(context, month_hours=adjustments.month_hours)
        figures = self._figures(
            graph, usage, adjustments, flows, excluded, memo, context, ends=False
        )
        bill = self._bill(
            graph, figures.at("mid"), adjustments, flows, excluded, None, memo, context
        )
        states = list(bill.states.values())
        unpriced = states.count(ResourceState.UNPRICED) + len(bill.partly)
        if unpriced and not (
            ResourceState.PRICED in states or ResourceState.PRICED_WITH_ASSUMPTIONS in states
        ):
            return None, unpriced
        # Added in the order of the line items: another order can round the last digit apart.
        amounts = (pc.item.monthly_usd for pc in bill.components)
        return sum((usd for usd in amounts if usd is not None), ZERO), unpriced

    def _figures(
        self,
        graph: EstimateGraph,
        usage: UsageMap,
        adjustments: PricingAdjustments,
        flows: Sequence[Flow],
        excluded: frozenset[str],
        memo: PricingMemo,
        context: UsageContext,
        *,
        ends: bool = True,
    ) -> _Figures:
        """Return the usage to price: what is given, what follows from it and what is worked out."""
        targets = memo.targets_in(graph)
        derived = derive_usage(graph, usage, context, targets)
        assumed = assumed_keys(derived.assumed)
        if not adjustments.worked_out_usage:
            return _Figures(usage, {"mid": derived.usage}, assumed, {})
        if memo.stack_facts is None:
            links = usage_links(graph, targets, context.month)
            memo.stack_facts = StackFacts(
                graph, self._catalog, self._prices, excluded, links, memo.facts_of
            )
        out = work_out(
            memo.stack_facts,
            derived.usage,
            requests_per_month=context.requests_per_month,
            bytes_out_per_month=(
                sum(f.bytes_per_month for f in flows if f.target not in graph.resources)
                if flows
                else None
            ),
            month_hours=context.month_hours,
            ends=ends,
        )
        for address, keys in assumed_keys(out.found).items():
            assumed[address] = assumed.get(address, _NONE_ASSUMED) | keys
        return _Figures(usage, out.usage, assumed, out.found)

    def _bill(
        self,
        graph: EstimateGraph,
        figures: tuple[UsageMap, UsageMap, dict[str, frozenset[str]]],
        adjustments: PricingAdjustments,
        flows: Sequence[Flow],
        excluded: frozenset[str],
        on_resource: Callable[[int, int], None] | None,
        memo: PricingMemo,
        context: UsageContext,
    ) -> _Bill:
        """Price every resource and settle what the account as a whole pays."""
        month_hours = adjustments.month_hours
        given, usage, assumed = figures
        graph = with_resources(graph, grown_disks(graph, usage))
        fitter = self._fitter(graph, excluded, memo)
        fitted = (
            fitter.fit(usage, context.time_profile, context.steady) if fitter is not None else None
        )
        if fitted is not None:
            graph = with_resources(graph, fitted.resources)
            flows = through_nodes(flows, graph.resources, fitted.hosts)
            for address, counts in fitted.figures.items():
                usage[address] = {**usage.get(address, {}), **counts}
                usage[address].pop("cpu_ms_per_s", None)
            for address, hours in node_credits(graph, fitted.figures, month_hours).items():
                if CREDITS_KEY not in given.get(address, {}):
                    usage[address][CREDITS_KEY] = hours
                    assumed[address] = assumed.get(address, _NONE_ASSUMED) - {CREDITS_KEY}
        components: list[PricedComponent] = []
        keys: dict[str, UsageKey] = {}
        states: dict[str, ResourceState] = {}
        reasons: dict[str, str] = {}
        partly: list[str] = []
        addresses = sorted(a for a, r in graph.resources.items() if r.mode != "data")
        total = len(addresses)
        stride = max(1, total // _PROGRESS_REPORTS)
        if on_resource is not None:
            on_resource(0, total)
        for done, address in enumerate(addresses, start=1):
            mine = assumed.get(address, _NONE_ASSUMED)
            key = keys[address] = usage_key(address, usage.get(address, {}), mine)
            state, reason, priced = self._memo_resource(
                key, graph.resources[address], graph, usage, excluded, memo, mine, month_hours
            )
            if adjustments.own_prices:
                state, reason, priced = with_own_prices(
                    graph.resources[address],
                    graph.region_of(address),
                    (state, reason, priced),
                    adjustments.own_prices,
                    month_hours,
                )
            states[address] = state
            if reason is not None:
                reasons[address] = reason
            components.extend(priced)
            if state is not ResourceState.UNPRICED and any(not p.item.priced for p in priced):
                partly.append(address)
            if on_resource is not None and (done % stride == 0 or done == total):
                on_resource(done, total)
        components.extend(
            hidden_components(
                graph,
                usage,
                flows,
                self._catalog,
                self._prices,
                excluded,
                memo,
                assumed,
                month_hours,
                keys,
            )
        )
        if memo.whole is None:
            counted = (r for a, r in graph.resources.items() if a not in excluded)
            memo.whole = (
                allowances_for(self._catalog.free_allowances(), counted, month_hours),
                *account_charges(graph, self._catalog, self._prices, excluded),
            )
        allowances, fees, plan_credits = memo.whole
        components.extend(fees)
        account = AccountPricing(components, allowances, plan_credits)
        components = account.settled(adjustments.free_allowances)
        committed, covered = commitment_components(
            components, adjustments.commitments, self._prices, self._catalog.commitment_names()
        )
        automatic = automatic_discounts(
            components, self._catalog.automatic_discounts(), covered, month_hours, graph.resources
        )
        components.extend([*committed, *automatic])
        components.extend(discount_components(components, adjustments.discount_pct))
        components.extend(credit_components(components, adjustments.credits_usd))
        components.sort(key=attrgetter("order"))
        return _Bill(
            components,
            usage,
            assumed,
            states,
            reasons,
            partly,
            allowances,
            plan_credits,
            graph,
            fitter,
            fitted,
        )

    def _fitter(
        self, graph: EstimateGraph, excluded: frozenset[str], memo: PricingMemo
    ) -> Fitter | None:
        """Return what fits the graph's pods onto its nodes, or ``None`` without a cluster."""
        if memo.fitter is not None:
            return memo.fitter
        if not isinstance(graph, FitGraph) or not any(
            CLUSTER in r.attributes for r in graph.resources.values()
        ):
            return None
        memo.fitter = Fitter(graph, self._prices, excluded)
        return memo.fitter

    def resource_cost(
        self,
        resource: Resource,
        graph: EstimateGraph,
        usage: UsageMap,
        memo: PricingMemo | None = None,
    ) -> tuple[ResourceState, Decimal | None, str | None]:
        """Price one resource on its own, without hidden-cost rules or adjustments.

        ``resource`` may differ from the graph's copy at its address (another machine type,
        say); its region and zone are still read from the graph.

        Args:
            resource: The resource to price.
            graph: The graph the resource sits in.
            usage: Monthly usage figures per address.
            memo: What earlier estimates of the graph priced.

        Returns:
            The resource's state, its monthly cost (``None`` when unpriced) and the reason
            it is unpriced, free or excluded.
        """
        state, reason, priced = self._resource(
            resource, graph, usage, frozenset(), memo or PricingMemo()
        )
        if state is ResourceState.UNPRICED or any(not pc.item.priced for pc in priced):
            return state, None, reason
        total = sum((pc.item.monthly_usd or ZERO for pc in priced), ZERO)
        return state, total, reason

    def _memo_resource(
        self,
        key: UsageKey,
        resource: Resource,
        graph: EstimateGraph,
        usage: UsageMap,
        excluded: frozenset[str],
        memo: PricingMemo,
        assumed: frozenset[str],
        month_hours: int,
    ) -> PricedResource:
        found = memo.resources.get(key)
        if found is None:
            found = self._resource(resource, graph, usage, excluded, memo, assumed, month_hours)
            memo.resources[key] = found
        return found

    def _resource(
        self,
        resource: Resource,
        graph: EstimateGraph,
        usage: UsageMap,
        excluded: frozenset[str],
        memo: PricingMemo,
        assumed: frozenset[str] = _NONE_ASSUMED,
        month_hours: int = HOURS_PER_MONTH,
    ) -> tuple[ResourceState, str | None, list[PricedComponent]]:
        if resource.address in excluded:
            return ResourceState.EXCLUDED, "excluded in this scenario", []
        carrier = cost_carrier(resource, graph.resources, self._catalog)
        if carrier is not None:
            return ResourceState.FREE, f"cost carried by parent {carrier}", []
        placed = resource.attributes.get(COST_STATE)
        if placed is not None and not placed.is_unknown:
            return ResourceState.FREE, str(placed.value), []
        if placed is not None:
            code = UnpricedReason.UNKNOWN_INPUT.value
            return ResourceState.UNPRICED, f"{code}: {placed.reason}", []
        declared = DECLARED_PRICE in resource.attributes
        model = self._catalog.cost_model(OUTSIDE_TYPE if declared else resource.type)
        if model is None:
            if self._catalog.is_free(resource.type):
                return ResourceState.FREE, f"free: the catalog lists {resource.type} as free", []
            code = UnpricedReason.NO_COST_MODEL.value
            return ResourceState.UNPRICED, f"{code}: {resource.type}", []
        facts, figures = memo.facts_of(resource, graph), usage.get(resource.address, {})
        priced = memo.outcomes.for_one_like(
            (model,),
            facts,
            usage_key(resource.address, figures, assumed)[1],
            lambda: self._price_model(model, facts, figures, memo.outcomes, assumed, month_hours),
        )
        if not priced:
            return ResourceState.FREE, f"free: {model.no_charge or _NOTHING_APPLIES}", []
        unpriced = [pc.item.reason for pc in priced if not pc.item.priced]
        if unpriced and not any(pc.item.monthly_usd for pc in priced):
            return ResourceState.UNPRICED, unpriced[0], priced
        with_assumptions = any(
            src is Source.ASSUMED for pc in priced for src in pc.item.input_sources.values()
        )
        state = ResourceState.PRICED_WITH_ASSUMPTIONS if with_assumptions else ResourceState.PRICED
        return state, unpriced[0] if unpriced else None, priced

    def _price_model(
        self,
        model: CostModel,
        facts: ResourceFacts,
        figures: Mapping[str, float | Unknown],
        outcomes: Outcomes,
        assumed: frozenset[str],
        month_hours: int,
    ) -> list[PricedComponent]:
        resource, attrs = facts.resource, facts.attrs
        region = _placement(facts.region, resource.placement.region, "region")
        zone = _placement(facts.zone, resource.placement.zone, "availability zone")
        plan = outcomes.group(model)
        base: dict[str, Any] = {
            "attrs": attrs,
            "usage": usage_activation(figures, plan.usage_keys, resource.address),
            "region": region,
            "zone": zone,
            "subnet_count": facts.subnet_count,
            "tables": model.tables,
            "month_hours": month_hours,
            "priced_on": outcomes.day(self._prices, resource.provider),
        }
        if plan.reads_spec:
            base["spec"] = machine_spec(self._prices, resource, attrs, region)
        out: list[PricedComponent] = []

        def price(component: CostComponent, refs: frozenset[str]) -> None:
            activation = dict(base)
            absent = {k for k in component.optional_usage_keys if k not in figures}
            if absent:  # another component may need the key; this one asks for it with has()
                activation["usage"] = {k: v for k, v in base["usage"].items() if k not in absent}
            if component.unit_bytes is not None:
                activation["unit_bytes"] = component.unit_bytes
            request = ComponentRequest(
                address=resource.address,
                provider=resource.provider,
                region=region if isinstance(region, str | Unknown) else _not_text(region),
                activation=activation,
                sources=mark_assumed(
                    _present(input_sources(refs, facts), component, figures), assumed
                ),
                category="fixed",
            )
            priced = outcomes.price(component, request, self._prices)
            if priced is not None:
                out.append(priced)

        left_out: list[tuple[CostComponent, frozenset[str]]] = []
        for component, refs in zip(model.components, plan.references, strict=True):
            if component.missing_usage(figures):
                left_out.append((component, refs))
            else:
                price(component, refs)
        if model.gaps:
            out.extend(_gaps(model, resource, {k: base[k] for k in _READ_BY_GAPS}))
        if not out and model.no_charge is None:
            # Nothing would show that this resource costs anything: ask for the figures instead.
            for component, refs in left_out:
                price(component, refs)
        return out


_READ_BY_GAPS: Final = ("attrs", "region", "tables", "priced_on")


def _gaps(
    model: CostModel, resource: Resource, activation: Mapping[str, Any]
) -> list[PricedComponent]:
    """Return an unpriced line for each shape of the resource the model has no price for."""
    out: list[PricedComponent] = []
    for gap in model.gaps:
        try:
            applies = cached_expression(gap.when).evaluate(activation)
        except ExpressionError:
            continue  # it reads an attribute the code leaves out, so the shape is not it
        if applies is not True:
            continue  # an unknown input already leaves the components that read it unpriced
        item = LineItem(
            address=resource.address,
            component_id=gap.id,
            category="fixed",
            quantity=None,
            unit="month",
            unit_price_usd=None,
            monthly_usd=None,
            priced=False,
            reason=f"{UnpricedReason.NO_COST_MODEL.value}: {gap.reason}",
        )
        out.append(PricedComponent(item, resource.provider, model.type))
    return out


def _with_ends(
    bill: _Bill,
    low: _Bill,
    high: _Bill,
    found: Mapping[tuple[str, str], Finding],
    adjustments: PricingAdjustments,
) -> tuple[list[PricedComponent], WorkedOutTotal | None]:
    """Mark the line items that rest on worked-out figures, and add up what those cost.

    ``low`` and ``high`` are the bill at the lowest and highest figures, with their own volume
    tiers and free allowances.
    """
    ends = [{pc.order: pc.item.monthly_usd or ZERO for pc in b.components} for b in (low, high)]
    out, worked = list(bill.components), set()
    for index, pc in enumerate(bill.components):
        names = (n.removeprefix("usage.") for n in pc.item.input_sources if n.startswith("usage."))
        figures = [found[pc.item.address, n] for n in names if (pc.item.address, n) in found]
        if not figures or pc.item.monthly_usd is None:
            continue
        costs = (*(end.get(pc.order, ZERO) for end in ends), pc.item.monthly_usd)
        cost = WorkedOutCost(
            low_usd=min(costs), high_usd=max(costs), figures=[f.figure() for f in figures]
        )
        out[index] = with_item(pc, {"worked_out": cost})
        worked.add(index)
    if not worked:
        return out, None
    rest = total_without(worked, bill.components, adjustments, bill.allowances, bill.plan_credits)
    totals = [
        sum((pc.item.monthly_usd or ZERO for pc in b.components), ZERO) for b in (bill, low, high)
    ]
    if rest is None:  # a volume past the last price tier: the lines as they are
        rest = totals[0] - sum((out[i].item.monthly_usd or ZERO for i in worked), ZERO)
    usd, least, most = (total - rest for total in totals)
    return out, WorkedOutTotal(
        usd=usd, low_usd=min(least, usd), high_usd=max(most, usd), lines=len(worked)
    )


def _node_costs(items: Sequence[LineItem]) -> dict[str, dict[str, Decimal | None]]:
    """Return the cost of each resource's own components: no traffic, addresses or logs."""
    out: dict[str, dict[str, Decimal | None]] = {}
    for item in items:
        if item.category == "hidden" and item.component_id not in NODE_FEES:
            continue
        if item.flow is None and not item.component_id.startswith("adjustment:"):
            out.setdefault(item.address, {})[item.component_id] = item.monthly_usd
    return out


def _present(
    sources: dict[str, Source], component: CostComponent, figures: Mapping[str, object]
) -> dict[str, Source]:
    """Leave out optional usage figures the resource does not have; they were not read."""
    for key in component.optional_usage_keys:
        if key not in figures:
            sources.pop(f"usage.{key}", None)
    return sources


def _placement(value: str | None, attr: AttrValue, what: str) -> object:
    if value is not None:
        return value
    plain = plain_value(attr)
    if plain is None or (isinstance(plain, Unknown) and plain.reason_text() == NOT_SET):
        return Unknown.of(f"the code does not say its {what}")
    return plain


def _not_text(value: object) -> Unknown:
    return Unknown.of(f"region is not a name: {value!r}")
