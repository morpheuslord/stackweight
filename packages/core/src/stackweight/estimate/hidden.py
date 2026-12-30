"""Hidden-cost rules: line items that configuration or topology implies.

Resource-scope rules run once per managed resource whose type the rule names, except
derived resources whose cost the parent carries: the parent's rules already count them. Their
expressions read ``resource`` (``type``, ``attrs`` as plain values, ``zone``, ``region``,
``subnet_count``),
``usage`` (the resource's usage figures) and ``unit_bytes``.

Flow-scope rules run once per data flow whose source type the rule names (or every flow for
``"*"``). Their expressions read ``flow``: ``bytes_per_month``, ``source_zone``,
``target_zone``, ``source_type``, ``target_type``, ``via_type`` (``null`` for an end that is
not a resource in the stack, such as ``internet``), ``source_attrs`` (the sending resource's
attributes as plain values), ``crosses_zone`` (both ends are resources
that may be in different zones; unknown when either zone is not known), ``cross_zone_share``
(the expected share of the bytes that cross zones) and ``leaves_provider`` (the target is
outside the stack or with another provider). ``balancer_spreads`` is whether one end is a
network load balancer that hands requests to targets in every zone, ``function_in_network``
whether one end is a function in a VPC. Hosted platforms run in the large clouds, so
``source_cloud``, ``target_cloud``, ``source_region`` and ``target_region`` say where each end
really runs (:mod:`stackweight.graph.hosting`), ``same_cloud`` whether that is one cloud,
``same_region`` whether both are known to be in one region of it, and ``crosses_region``
whether they are known to be in two. The rules of every provider at either end or in between
run, each pricing in its own end's region.

``cross_zone_share`` is 1 or 0 when both ends have one known zone. A resource the provider
places in one of several zones (a database in a two-zone subnet group, a cache node) has its
zone list, and a resource with no zone at all the zones the stack uses in its region (when it
uses two or more). The share is then the chance that the two ends sit in different zones,
``1 - common / (a x b)``, and the line item reads the zone as an assumed input.

A rule whose ``unless`` is true does not fire. A rule whose condition cannot be decided gives
unpriced line items carrying the reason, so a possible charge is shown rather than dropped.
Flows that touch an excluded resource are skipped; the load engine reports them as unserved.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from stackweight.catalog import Catalog
from stackweight.catalog.activation import plain_value
from stackweight.catalog.expansions import cost_carrier
from stackweight.catalog.filters import cached_expression
from stackweight.catalog.schema import CostComponent, HiddenRule
from stackweight.estimate.components import (
    ComponentRequest,
    Outcomes,
    PricedComponent,
    unpriced_component,
)
from stackweight.estimate.inputs import (
    EstimateGraph,
    ResourceFacts,
    input_sources,
    mark_assumed,
    usage_activation,
)
from stackweight.estimate.machine import machine_spec
from stackweight.estimate.memo import FlowFacts, FlowRule, PricingMemo, UsageKey, usage_key
from stackweight.estimate.model import Flow, LineItem, UnpricedReason, UsageMap
from stackweight.expr import ExpressionError
from stackweight.graph.hosting import Hosting, hosting_of
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source, Unknown
from stackweight.pricing.source import PriceSource
from stackweight.units import HOURS_PER_MONTH

__all__ = ["hidden_components", "hidden_line_items", "resource_hidden_components"]


def hidden_line_items(
    graph: EstimateGraph,
    usage: UsageMap,
    flows: Sequence[Flow],
    catalog: Catalog,
    prices: PriceSource,
    excluded: frozenset[str] = frozenset(),
) -> list[LineItem]:
    """Return the line items every hidden-cost rule adds, with category ``hidden``.

    Args:
        graph: The stack graph.
        usage: Monthly usage figures per resource address.
        flows: Data flows from the load engine.
        catalog: The catalog holding the rules.
        prices: The price source.
        excluded: Addresses toggled off in the scenario.
    """
    return [pc.item for pc in hidden_components(graph, usage, flows, catalog, prices, excluded)]


def hidden_components(
    graph: EstimateGraph,
    usage: UsageMap,
    flows: Sequence[Flow],
    catalog: Catalog,
    prices: PriceSource,
    excluded: frozenset[str] = frozenset(),
    memo: PricingMemo | None = None,
    assumed: Mapping[str, frozenset[str]] | None = None,
    month_hours: int = HOURS_PER_MONTH,
    keys: Mapping[str, UsageKey] | None = None,
) -> list[PricedComponent]:
    """Like :func:`hidden_line_items`, keeping what the engine needs for totals and range.

    ``memo`` keeps items between estimates of the same graph (see
    :class:`~stackweight.estimate.memo.PricingMemo`); ``assumed`` names the usage figures of
    each address that the engine derived from an assumption; ``month_hours`` is the length of
    the month hourly charges run for; ``keys`` are the :func:`usage_key` of every resource that
    is no data source, sorted by address, for a caller that has them already.
    """
    memo = memo if memo is not None else PricingMemo()
    out: list[PricedComponent] = []
    assumed = assumed if assumed is not None else {}
    if keys is None:
        keys = {
            address: usage_key(address, usage.get(address, {}), assumed.get(address, ()))
            for address in sorted(a for a, r in graph.resources.items() if r.mode != "data")
        }
    for address, key in keys.items():
        if address in excluded:
            continue
        found = memo.hidden.get(key)
        if found is None:
            resource, mine = graph.resources[address], assumed.get(address, frozenset())
            found = memo.hidden[key] = (
                resource_hidden_components(
                    resource, graph, usage, catalog, prices, month_hours, memo, mine
                )
                if cost_carrier(resource, graph.resources, catalog) is None
                else []
            )
        out.extend(found)
    if not flows:
        return out
    if memo.region_zones is None:
        memo.region_zones = _region_zones(graph)
    for flow in flows:
        if flow.source in excluded or flow.target in excluded or flow.via in excluded:
            continue
        flow_key = (flow.source, flow.target, flow.via, flow.assumed)
        facts = memo.flows.get(flow_key)
        if facts is None:
            facts = memo.flows[flow_key] = _flow_facts(flow, graph, catalog, memo)
        if facts.rules:
            out.extend(_flow_rules(flow, facts, prices, memo.outcomes))
    return out


def resource_hidden_components(
    resource: Resource,
    graph: EstimateGraph,
    usage: UsageMap,
    catalog: Catalog,
    prices: PriceSource,
    month_hours: int = HOURS_PER_MONTH,
    memo: PricingMemo | None = None,
    assumed: frozenset[str] = frozenset(),
) -> list[PricedComponent]:
    """Return the hidden charges of one resource, which may differ from the graph's copy."""
    rules = catalog.hidden_rules_for(resource.provider, "resource", resource.type)
    if not rules:
        return []
    memo = memo if memo is not None else PricingMemo()
    facts = memo.facts_of(resource, graph)
    figures = usage.get(resource.address, {})
    outcomes = memo.outcomes
    return outcomes.for_one_like(
        rules,
        facts,
        usage_key(resource.address, figures, assumed)[1],
        lambda: [
            component
            for rule in rules
            for component in _resource_rule(
                rule, facts, figures, prices, outcomes, assumed, month_hours
            )
        ],
    )


def _region_zones(graph: EstimateGraph) -> dict[str, frozenset[str]]:
    """Return the zones the stack's resources use, per region."""
    found: dict[str, set[str]] = {}
    for address, resource in graph.resources.items():
        region = graph.region_of(address)
        if region is None or resource.mode == "data":
            continue
        found.setdefault(region, set()).update(graph.zones_of(address))
    return {region: frozenset(zones) for region, zones in found.items() if zones}


def _candidate_zones(
    graph: EstimateGraph, resource: Resource, region_zones: Mapping[str, frozenset[str]]
) -> tuple[frozenset[str], bool]:
    """Return the zones ``resource`` may be in, and whether that is assumed (not one zone)."""
    zones = frozenset(graph.zones_of(resource.address))
    if len(zones) == 1:
        return zones, False
    if zones:
        return zones, True
    region = graph.region_of(resource.address)
    candidates = region_zones.get(region, frozenset()) if region is not None else frozenset()
    # One zone in use says little about where an unplaced resource runs: leave it unknown.
    return (candidates if len(candidates) > 1 else frozenset()), True


def _cross_share(
    graph: EstimateGraph,
    source: Resource,
    target: Resource,
    region_zones: Mapping[str, frozenset[str]],
) -> tuple[float | None, bool]:
    """Return the expected share of a flow's bytes that crosses zones, and if it is assumed.

    ``None`` when either end's zones are not known at all.
    """
    a, a_assumed = _candidate_zones(graph, source, region_zones)
    b, b_assumed = _candidate_zones(graph, target, region_zones)
    if not a or not b:
        return None, False
    same = len(a & b) / (len(a) * len(b))
    return 1.0 - same, a_assumed or b_assumed


def _zone(graph: EstimateGraph, resource: Resource) -> str | Unknown:
    return _place(graph.zone_of(resource.address), resource.placement.zone, "zone")


def _region(graph: EstimateGraph, resource: Resource) -> str | Unknown:
    return _place(graph.region_of(resource.address), resource.placement.region, "region")


def _place(known: str | None, written: AttrValue, kind: str) -> str | Unknown:
    if known is not None:
        return known
    value = plain_value(written)
    return value if isinstance(value, Unknown) else Unknown.of(f"{kind} not known")


def _resource_rule(
    rule: HiddenRule,
    facts: ResourceFacts,
    figures: Mapping[str, float | Unknown],
    prices: PriceSource,
    outcomes: Outcomes,
    assumed: frozenset[str],
    month_hours: int,
) -> list[PricedComponent]:
    resource = facts.resource
    region = _place(facts.region, resource.placement.region, "region")
    plan = outcomes.group(rule)
    activation: dict[str, Any] = {
        "resource": {
            "type": resource.type,
            "attrs": facts.attrs,
            "zone": _place(facts.zone, resource.placement.zone, "zone"),
            "region": region,
            "subnet_count": facts.subnet_count,
        },
        "usage": usage_activation(figures, plan.usage_keys, resource.address),
        "tables": rule.tables,
        "month_hours": month_hours,
        "priced_on": outcomes.day(prices, resource.provider),
    }
    if plan.reads_spec:
        activation["spec"] = machine_spec(prices, resource, facts.attrs, region)
    fires, blocked = _decide(rule, activation)
    if not fires and blocked is None:
        return []
    out: list[PricedComponent] = []
    for component, refs in zip(rule.components, plan.references, strict=True):
        if component.missing_usage(figures):
            continue
        request = ComponentRequest(
            address=resource.address,
            provider=resource.provider,
            region=region,
            activation=_in_units(activation, component),
            sources=mark_assumed(input_sources(refs, facts), assumed),
            category="hidden",
            rule_id=rule.id,
        )
        if blocked is not None:
            out.append(unpriced_component(component, request, blocked))
        elif (priced := outcomes.price(component, request, prices)) is not None:
            out.append(priced)
    return out


def _in_units(activation: dict[str, Any], component: CostComponent) -> dict[str, Any]:
    """Return ``activation`` with the component's ``unit_bytes``, when it has any."""
    if component.unit_bytes is None:
        return activation
    return {**activation, "unit_bytes": component.unit_bytes}


def _flow_facts(flow: Flow, graph: EstimateGraph, catalog: Catalog, memo: PricingMemo) -> FlowFacts:
    """Work out what flow-scope rules read of a flow, and which of them may fire."""
    source = graph.resources.get(flow.source)
    target = graph.resources.get(flow.target)
    via = graph.resources.get(flow.via) if flow.via is not None else None
    zones = {
        name: _zone(graph, end) if end is not None else None
        for name, end in (("source_zone", source), ("target_zone", target))
    }
    where = _places(graph, source, target)
    leaves = target is None or (source is not None and target.provider != source.provider)
    crosses, share, share_assumed = (
        (False, 0.0, False)
        if leaves or source is None or target is None
        else _zone_crossing(graph, source, target, zones, memo.region_zones or {})
    )
    if isinstance(crosses, Unknown) and where["crosses_region"]:
        crosses, share = True, 1.0
    values: dict[str, Any] = {
        **zones,
        "source_type": source.type if source else None,
        "source_attrs": memo.facts_of(source, graph).attrs if source else {},
        "target_type": target.type if target else None,
        "via_type": via.type if via else None,
        "crosses_zone": crosses,
        "cross_zone_share": share,
        "leaves_provider": leaves,
        "balancer_spreads": any(
            end is not None and _spreads(end, memo.facts_of(end, graph).attrs)
            for end in (source, target)
        ),
        "function_in_network": any(
            end is not None
            and end.type == "aws_lambda_function"
            and bool(memo.facts_of(end, graph).attrs.get("vpc_config"))
            for end in (source, target)
        ),
        **where,
    }
    by_provider: dict[str, Resource] = {}
    for end in (source, target, via):
        if end is not None:
            by_provider.setdefault(end.provider, end)
    rules: list[FlowRule] = []
    alike = tuple(value for name, value in values.items() if name != "source_attrs")
    for provider, end in by_provider.items():
        decided = memo.decisions.get((provider, alike))
        if decided is None:
            found = catalog.hidden_rules_for(provider, "flow", source.type if source else None)
            decided = memo.decisions[provider, alike] = [
                (rule, _decide(rule, {"flow": values}) if _names_only(rule) else None)
                for rule in found
            ]
        for rule, kept in decided:
            decision = kept
            if decision is None and _bytes_blind(rule):
                decision = _decide(rule, {"flow": values})
            if decision != (False, None):
                # A gateway charges at the price of its own region, wherever the data comes from.
                place = via if via is not None and "via_type" in _reads(rule) else end
                rules.append(FlowRule(rule, end, _region(graph, place), decision))
    return FlowFacts(values, share_assumed, rules)


def _flow_rules(
    flow: Flow, facts: FlowFacts, prices: PriceSource, outcomes: Outcomes
) -> list[PricedComponent]:
    activation: dict[str, Any] = {"flow": {**facts.values, "bytes_per_month": flow.bytes_per_month}}
    out: list[PricedComponent] = []
    for applying in facts.rules:
        rule = applying.rule
        fires, blocked = applying.decision or _decide(rule, activation)
        if not fires and blocked is None:
            continue
        for component, refs in zip(rule.components, outcomes.group(rule).references, strict=True):
            request = ComponentRequest(
                address=applying.end.address,
                provider=applying.end.provider,
                region=applying.region,
                activation=_in_units(activation, component),
                sources=_flow_sources(refs, flow, facts.share_assumed),
                category="hidden",
                rule_id=rule.id,
                flow=flow,
            )
            if blocked is not None:
                out.append(unpriced_component(component, request, blocked))
            elif (priced := outcomes.price(component, request, prices)) is not None:
                out.append(priced)
    return out


def _spreads(balancer: Resource, attrs: Mapping[str, Any]) -> bool:
    """Whether a load balancer whose traffic between zones is charged sends it to every zone.

    An application or classic load balancer does so for free. A network or gateway load
    balancer stays in the zone until its cross-zone load balancing is switched on.
    """
    return (
        balancer.type == "aws_lb"
        and attrs.get("load_balancer_type") in ("network", "gateway")
        and attrs.get("enable_cross_zone_load_balancing") is True
    )


def _zone_crossing(
    graph: EstimateGraph,
    source: Resource,
    target: Resource,
    zones: Mapping[str, str | Unknown | None],
    region_zones: Mapping[str, frozenset[str]],
) -> tuple[bool | Unknown, float | Unknown, bool]:
    """Return whether two resources sit in different zones, the share that does, and if assumed."""
    a, b = graph.zones_of(source.address), graph.zones_of(target.address)
    if len(a) == 1 and len(b) == 1:
        return a != b, 1.0 if a != b else 0.0, False
    expected, assumed = _cross_share(graph, source, target, region_zones)
    if expected is not None:
        return expected > 0, expected, assumed
    ends = (zones["source_zone"], zones["target_zone"])
    unknowns = [z for z in ends if isinstance(z, Unknown)] or [Unknown.of("zone not known")]
    crosses = unknowns[0] if len(unknowns) == 1 else unknowns[0].merge(unknowns[1])
    return crosses, crosses, assumed


def _places(
    graph: EstimateGraph, source: Resource | None, target: Resource | None
) -> dict[str, object]:
    """Return the cloud and region facts of a flow's two ends."""
    a, b = (
        hosting_of(end, graph.region_of(end.address)) if end is not None else Hosting(None, None)
        for end in (source, target)
    )
    same_cloud = a.cloud is not None and a.cloud == b.cloud
    known = a.region is not None and b.region is not None
    return {
        "source_cloud": a.cloud,
        "target_cloud": b.cloud,
        "source_region": a.region,
        "target_region": b.region,
        "same_cloud": same_cloud,
        "same_region": same_cloud and known and a.region == b.region,
        "crosses_region": same_cloud and known and a.region != b.region,
    }


def _rules_out(unless: str, condition: Mapping[str, Any]) -> bool:
    """Whether a rule's ``unless`` is true; an unknown value or a failure leaves it to ``when``."""
    try:
        return cached_expression(unless).evaluate(condition) is True
    except ExpressionError:
        return False


def _decide(rule: HiddenRule, activation: Mapping[str, Any]) -> tuple[bool, str | None]:
    """Return whether the rule fires, or the reason it cannot be decided."""
    condition = dict(activation)
    unit_bytes = next((c.unit_bytes for c in rule.components if c.unit_bytes is not None), None)
    if unit_bytes is not None:
        # A condition may compare a byte figure in its components' unit.
        condition["unit_bytes"] = unit_bytes
    if rule.unless is not None and _rules_out(rule.unless, condition):
        return False, None
    try:
        fires = cached_expression(rule.when).evaluate(condition)
    except ExpressionError as exc:
        return False, f"{UnpricedReason.EXPRESSION_FAILED.value}: {exc}"
    if isinstance(fires, Unknown):
        return False, f"{UnpricedReason.UNKNOWN_INPUT.value}: {fires.reason_text()}"
    return fires is True, None


def _reads(rule: HiddenRule) -> frozenset[str]:
    """Return the names of the flow the rule's conditions read; ``*`` when that is not known."""
    try:
        refs = cached_expression(rule.when).references
        if rule.unless is not None:
            refs = refs | cached_expression(rule.unless).references
    except ExpressionError:
        return frozenset("*")
    names = {ref.split(".")[1] if "." in ref else "*" for ref in refs if ref != "unit_bytes"}
    return frozenset(names)


def _bytes_blind(rule: HiddenRule) -> bool:
    """Whether the rule's conditions ignore the flow's bytes, so a decision can be kept."""
    return _reads(rule).isdisjoint({"*", "bytes_per_month"})


def _names_only(rule: HiddenRule) -> bool:
    """Whether they also ignore the source's attributes, so like flows share the decision."""
    return _reads(rule).isdisjoint({"*", "bytes_per_month", "source_attrs"})


def _flow_sources(
    references: frozenset[str], flow: Flow | None, zone_assumed: bool
) -> dict[str, Source]:
    """Flow-scope rules read the flow's bytes, which come from the load engine's usage.

    The bytes are assumed when the flow's size per call is an assumed default; the zones
    are assumed when the expected cross-zone share was read for an end placed by the
    provider.
    """
    out: dict[str, Source] = {}
    if "flow.bytes_per_month" in references or "flow" in references:
        assumed = flow is not None and flow.assumed
        out["flow.bytes_per_month"] = Source.ASSUMED if assumed else Source.USAGE
    if zone_assumed and "flow.cross_zone_share" in references:
        out["zone"] = Source.ASSUMED
    return out
