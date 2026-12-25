"""The estimate engine: line items with provenance, totals and coverage.

For each managed resource, in address order: an excluded resource gets state ``excluded``
and no line items; a derived node whose cost is carried by its parent is ``free``; a type
with no cost model is ``free`` when the catalog lists it as free and ``unpriced``
(``no_cost_model``) otherwise. Every other resource has each cost component priced by
:func:`~stackweight.estimate.components.price_component`. A resource is ``unpriced`` when any
component is, ``priced_with_assumptions`` when a priced component read an assumed input, and
``priced`` otherwise. Data sources are not resources that cost money and are left out.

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
from decimal import Decimal
from typing import Any

from stackweight.catalog import Catalog
from stackweight.catalog.activation import plain_attributes, plain_value, subnet_count
from stackweight.catalog.expansions import cost_carrier
from stackweight.catalog.schema import CostComponent, CostModel
from stackweight.estimate.account import AccountPricing
from stackweight.estimate.account_charges import account_charges
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.alternatives import alternatives
from stackweight.estimate.commitments import commitment_components
from stackweight.estimate.components import (
    ComponentRequest,
    PricedComponent,
    component_references,
    price_component,
)
from stackweight.estimate.coverage import compute_coverage, compute_totals
from stackweight.estimate.derived import UsageContext, derive_usage
from stackweight.estimate.hidden import hidden_components
from stackweight.estimate.inputs import (
    EstimateGraph,
    assumed_keys,
    input_sources,
    mark_assumed,
    usage_activation,
    with_resources,
)
from stackweight.estimate.memo import PricedResource, PricingMemo, usage_key
from stackweight.estimate.model import (
    ZERO,
    Estimate,
    Flow,
    LineItem,
    ResourceState,
    UnpricedReason,
    UsageMap,
)
from stackweight.estimate.settle import cost_range, discount_components, display_total
from stackweight.expr import ExpressionError
from stackweight.graph.outside import DECLARED_PRICE, OUTSIDE_TYPE
from stackweight.kubernetes.fitting import FitGraph, Fitter, with_costs
from stackweight.kubernetes.flows import through_nodes
from stackweight.kubernetes.states import CLUSTER, COST_STATE
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source, Unknown
from stackweight.pricing.declared import DeclaredPrices
from stackweight.pricing.source import PriceSource

__all__ = ["INSTANCE_TYPE_ATTRIBUTES", "EstimateEngine", "machine_type_name"]

INSTANCE_TYPE_ATTRIBUTES: Mapping[str, tuple[str, ...]] = {
    # instance_class: RDS; node_type: ElastiCache.
    "aws": ("instance_type", "instance_class", "node_type"),
    "azure": ("size", "sku", "vm_size"),
    # settings.tier: the Cloud SQL tier, read from the first settings block.
    # node_config.machine_type: a GKE node pool.
    "gcp": ("machine_type", "settings.tier", "node_config.machine_type"),
}
"""Attributes that name a machine type, read to look up ``spec`` for component expressions.

A dotted name is a path into nested blocks; a block given as a list is read at index 0, so
``settings.tier`` reads ``settings[0].tier``. The first name that is set wins.
"""


def machine_type_name(provider: str, attrs: Mapping[str, Any]) -> str | Unknown | None:
    """Return the machine type a resource names, from its plain attribute values.

    Args:
        provider: The resource's provider.
        attrs: Attribute values as :func:`~stackweight.catalog.activation.plain_attributes`
            returns them.

    Returns:
        The first name in :data:`INSTANCE_TYPE_ATTRIBUTES` that holds text, the ``Unknown`` met
        on the way to it, or ``None`` when no such attribute is set.
    """
    for name in INSTANCE_TYPE_ATTRIBUTES.get(provider, ()):
        value = _at_path(attrs, name.split("."))
        if isinstance(value, Unknown | str):
            return value
    return None


def _at_path(value: object, path: list[str]) -> object:
    for key in path:
        if isinstance(value, list):
            value = value[0] if value else None
        if isinstance(value, Unknown):
            return value
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return value


_PROGRESS_REPORTS = 50
"""Most pricing progress reports in one estimate."""
_CATEGORY_ORDER = {"fixed": 0, "usage": 1, "hidden": 2}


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
            memo: Parts priced by earlier estimates of the same graph and excluded
                addresses (see :class:`~stackweight.estimate.memo.PricingMemo`); filled as
                parts are priced.
            context: Settings for the usage the engine derives before pricing (see
                :mod:`stackweight.estimate.derived`); the defaults when ``None``.

        Returns:
            The estimate.
        """
        context = context or UsageContext()
        derived = derive_usage(graph, usage, context)
        usage, assumed = derived.usage, derived.assumed
        fitter = self._fitter(graph, excluded, memo)
        fitted = fitter.fit(usage, context.time_profile) if fitter is not None else None
        if fitted is not None:
            graph = with_resources(graph, fitted.resources)
            flows = through_nodes(flows, graph.resources, fitted.hosts)
            for address, counts in fitted.figures.items():
                usage[address] = {**usage.get(address, {}), **counts}
        components: list[PricedComponent] = []
        states: dict[str, ResourceState] = {}
        reasons: dict[str, str] = {}
        addresses = sorted(a for a, r in graph.resources.items() if r.mode != "data")
        total = len(addresses)
        stride = max(1, total // _PROGRESS_REPORTS)
        if on_resource is not None:
            on_resource(0, total)
        for done, address in enumerate(addresses, start=1):
            state, reason, priced = self._memo_resource(
                graph.resources[address], graph, usage, excluded, memo, assumed
            )
            states[address] = state
            if reason is not None:
                reasons[address] = reason
            components.extend(priced)
            if on_resource is not None and (done % stride == 0 or done == total):
                on_resource(done, total)
        components.extend(
            hidden_components(
                graph, usage, flows, self._catalog, self._prices, excluded, memo, assumed
            )
        )
        allowances = self._catalog.free_allowances()
        fees, plan_credits = account_charges(graph, self._catalog, self._prices, excluded)
        components.extend(fees)
        account = AccountPricing(components, allowances, plan_credits)
        components = account.settled(adjustments.free_allowances)
        components.extend(commitment_components(components, adjustments.commitments, self._prices))
        components.extend(discount_components(components, adjustments.discount_pct))
        components.sort(key=_order)
        line_items = [pc.item for pc in components]
        offered = alternatives(graph, usage, line_items, self._catalog, self._prices, excluded)
        totals = compute_totals(components)
        usd_range = cost_range(components, adjustments, allowances, plan_credits)
        display = (
            display_total(totals.total_usd, usd_range, adjustments.display)
            if adjustments.display is not None
            else None
        )
        snapshot_ids = {
            pc.provider: pc.item.snapshot_id for pc in components if pc.item.snapshot_id is not None
        }
        clusters = (
            with_costs(fitted.clusters, fitter, _node_costs(line_items))
            if fitted is not None and fitter is not None
            else []
        )
        return Estimate(
            clusters=clusters,
            line_items=line_items,
            alternatives=offered,
            month=context.month,
            viewers=dict(context.viewers) if context.viewers else None,
            resource_states=states,
            resource_reasons=reasons,
            totals=totals,
            coverage=compute_coverage(states, reasons),
            range_usd=usd_range,
            snapshot_ids=dict(sorted(snapshot_ids.items())),
            display=display,
        )

    def _fitter(
        self, graph: EstimateGraph, excluded: frozenset[str], memo: PricingMemo | None
    ) -> Fitter | None:
        """Return what fits the graph's pods onto its nodes, or ``None`` without a cluster."""
        if memo is not None and memo.fitter is not None:
            return memo.fitter
        if not isinstance(graph, FitGraph) or not any(
            CLUSTER in r.attributes for r in graph.resources.values()
        ):
            return None
        fitter = Fitter(graph, self._prices, excluded)
        if memo is not None:
            memo.fitter = fitter
        return fitter

    def resource_cost(
        self, resource: Resource, graph: EstimateGraph, usage: UsageMap
    ) -> tuple[ResourceState, Decimal | None, str | None]:
        """Price one resource on its own, without hidden-cost rules or adjustments.

        ``resource`` may differ from the graph's copy at its address (another machine type,
        say); its region and zone are still read from the graph.

        Args:
            resource: The resource to price.
            graph: The graph the resource sits in.
            usage: Monthly usage figures per address.

        Returns:
            The resource's state, its monthly cost (``None`` when unpriced) and the reason
            it is unpriced, free or excluded.
        """
        state, reason, priced = self._resource(resource, graph, usage, frozenset())
        if state is ResourceState.UNPRICED:
            return state, None, reason
        total = sum((pc.item.monthly_usd or ZERO for pc in priced), ZERO)
        return state, total, reason

    def _memo_resource(
        self,
        resource: Resource,
        graph: EstimateGraph,
        usage: UsageMap,
        excluded: frozenset[str],
        memo: PricingMemo | None,
        assumed: frozenset[tuple[str, str]] = frozenset(),
    ) -> PricedResource:
        if memo is None:
            return self._resource(resource, graph, usage, excluded, assumed)
        mine = assumed_keys(assumed, resource.address)
        key = usage_key(resource.address, usage.get(resource.address, {}), mine)
        found = memo.resources.get(key)
        if found is None:
            found = self._resource(resource, graph, usage, excluded, assumed)
            memo.resources[key] = found
        return found

    def _resource(
        self,
        resource: Resource,
        graph: EstimateGraph,
        usage: UsageMap,
        excluded: frozenset[str],
        assumed: frozenset[tuple[str, str]] = frozenset(),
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
        priced = self._price_model(
            model,
            resource,
            graph,
            usage.get(resource.address, {}),
            assumed_keys(assumed, resource.address),
        )
        unpriced = [pc.item.reason for pc in priced if not pc.item.priced]
        if unpriced:
            return ResourceState.UNPRICED, unpriced[0], priced
        with_assumptions = any(
            src is Source.ASSUMED for pc in priced for src in pc.item.input_sources.values()
        )
        state = ResourceState.PRICED_WITH_ASSUMPTIONS if with_assumptions else ResourceState.PRICED
        return state, None, priced

    def _price_model(
        self,
        model: CostModel,
        resource: Resource,
        graph: EstimateGraph,
        figures: Mapping[str, float | Unknown],
        assumed: frozenset[str] = frozenset(),
    ) -> list[PricedComponent]:
        region = _placement(graph.region_of(resource.address), resource.placement.region)
        zone = _placement(graph.zone_of(resource.address), resource.placement.zone)
        attrs = plain_attributes(resource.attributes)
        keys = sorted({k for c in model.components for k in c.usage_keys})
        base: dict[str, Any] = {
            "attrs": attrs,
            "usage": usage_activation(figures, keys, resource.address),
            "region": region,
            "zone": zone,
            "subnet_count": subnet_count(resource),
        }
        out: list[PricedComponent] = []
        for component in model.components:
            if component.missing_usage(figures):
                continue
            try:
                refs = component_references(component)
            except ExpressionError:  # reported as an unpriced item by price_component
                refs = frozenset()
            activation = dict(base)
            absent = {k for k in component.optional_usage_keys if k not in figures}
            if absent:  # another component may need the key; this one asks for it with has()
                activation["usage"] = {k: v for k, v in base["usage"].items() if k not in absent}
            if component.unit_bytes is not None:
                activation["unit_bytes"] = component.unit_bytes
            if any(r == "spec" or r.startswith("spec.") for r in refs):
                activation["spec"] = self._spec(resource, attrs, region)
            request = ComponentRequest(
                address=resource.address,
                provider=resource.provider,
                region=region if isinstance(region, str | Unknown) else _not_text(region),
                activation=activation,
                sources=mark_assumed(
                    _present(input_sources(refs, resource), component, figures), assumed
                ),
                category="fixed",
            )
            priced = price_component(component, request, self._prices)
            if priced is not None:
                out.append(priced)
        return out

    def _spec(
        self, resource: Resource, attrs: Mapping[str, Any], region: object
    ) -> dict[str, Any] | Unknown:
        if not isinstance(region, str):
            return region if isinstance(region, Unknown) else Unknown.of("region not known")
        value = machine_type_name(resource.provider, attrs)
        if value is None:
            return Unknown.of(f"{resource.type} names no machine type")
        if isinstance(value, Unknown):
            return value
        spec = self._prices.instance_spec(resource.provider, value, region)
        if spec is None:
            return Unknown.of(f"no published size for {value} in {region}")
        return spec.model_dump()


def _node_costs(items: Sequence[LineItem]) -> dict[str, dict[str, Decimal | None]]:
    """Return the cost of each resource's own components, without its traffic."""
    out: dict[str, dict[str, Decimal | None]] = {}
    for item in items:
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


def _placement(value: str | None, attr: AttrValue) -> object:
    if value is not None:
        return value
    plain = plain_value(attr)
    return plain if plain is not None else Unknown.of("not set")


def _not_text(value: object) -> Unknown:
    return Unknown.of(f"region is not a name: {value!r}")


def _order(pc: PricedComponent) -> tuple[str, bool, int, str, str, str]:
    item: LineItem = pc.item
    flow = item.flow
    flow_key = f"{flow.source}>{flow.target}>{flow.via or ''}" if flow is not None else ""
    return (
        item.address,
        item.component_id.startswith("adjustment:"),
        _CATEGORY_ORDER[item.category],
        item.rule_id or "",
        item.component_id,
        flow_key,
    )
