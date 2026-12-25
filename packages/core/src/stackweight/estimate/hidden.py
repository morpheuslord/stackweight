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
outside the stack or with another provider). Hosted platforms run in the large clouds, so
``source_cloud``, ``target_cloud`` and ``target_region`` say where each end really runs
(:mod:`stackweight.graph.hosting`), ``same_cloud`` whether that is one cloud, ``same_region``
whether both are known to be in one region of it, and ``crosses_region`` whether they are
known to be in two. The rules of every provider at either end or in between run, each pricing
in its own end's region.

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
from stackweight.catalog.activation import plain_attributes, plain_value, subnet_count
from stackweight.catalog.expansions import cost_carrier
from stackweight.catalog.filters import cached_expression
from stackweight.catalog.schema import CostComponent, HiddenRule
from stackweight.estimate.components import (
    ComponentRequest,
    PricedComponent,
    component_references,
    price_component,
    unpriced_component,
)
from stackweight.estimate.inputs import (
    EstimateGraph,
    assumed_keys,
    input_sources,
    mark_assumed,
    usage_activation,
)
from stackweight.estimate.machine import machine_spec
from stackweight.estimate.memo import FlowDecisionKey, PricingMemo, usage_key
from stackweight.estimate.model import Flow, LineItem, UnpricedReason, UsageMap
from stackweight.expr import ExpressionError
from stackweight.graph.hosting import Hosting, hosting_of
from stackweight.models.resource import Resource
from stackweight.models.values import Source, Unknown
from stackweight.pricing.day import pricing_day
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
    assumed: frozenset[tuple[str, str]] = frozenset(),
    month_hours: int = HOURS_PER_MONTH,
) -> list[PricedComponent]:
    """Like :func:`hidden_line_items`, keeping what the engine needs for totals and range.

    ``memo`` keeps resource-scope items between estimates of the same graph (see
    :class:`~stackweight.estimate.memo.PricingMemo`); ``assumed`` names the ``(address,
    key)`` usage figures the engine derived from an assumption; ``month_hours`` is the length
    of the month hourly charges run for.
    """
    out: list[PricedComponent] = []
    for address in sorted(graph.resources):
        resource = graph.resources[address]
        if resource.mode == "data" or address in excluded:
            continue
        if cost_carrier(resource, graph.resources, catalog) is not None:
            continue
        mine = assumed_keys(assumed, address)
        key = usage_key(address, usage.get(address, {}), mine) if memo is not None else None
        for rule in catalog.hidden_rules(resource.provider):
            if rule.scope != "resource" or not _applies(rule, resource.type):
                continue
            if memo is None or key is None:
                out.extend(_resource_rule(rule, resource, graph, usage, prices, mine, month_hours))
                continue
            found = memo.hidden.get((rule.id, key))
            if found is None:
                found = _resource_rule(rule, resource, graph, usage, prices, mine, month_hours)
                memo.hidden[(rule.id, key)] = found
            out.extend(found)
    region_zones: Mapping[str, frozenset[str]] = {}
    if flows:
        if memo is None:
            region_zones = _region_zones(graph)
        else:
            if memo.region_zones is None:
                memo.region_zones = _region_zones(graph)
            region_zones = memo.region_zones
    sources = memo.flow_sources if memo is not None else {}
    for flow in flows:
        if {flow.source, flow.target, flow.via} & excluded:
            continue
        decisions = memo.flow_decisions if memo is not None else None
        out.extend(_flow_rules(flow, graph, catalog, prices, region_zones, sources, decisions))
    return out


def resource_hidden_components(
    resource: Resource,
    graph: EstimateGraph,
    usage: UsageMap,
    catalog: Catalog,
    prices: PriceSource,
    month_hours: int = HOURS_PER_MONTH,
) -> list[PricedComponent]:
    """Return the hidden charges of one resource, which may differ from the graph's copy."""
    return [
        component
        for rule in catalog.hidden_rules(resource.provider)
        if rule.scope == "resource" and _applies(rule, resource.type)
        for component in _resource_rule(
            rule, resource, graph, usage, prices, month_hours=month_hours
        )
    ]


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


def _applies(rule: HiddenRule, type_name: str | None) -> bool:
    return "*" in rule.applies_to or (type_name is not None and type_name in rule.applies_to)


def _zone(graph: EstimateGraph, resource: Resource) -> str | Unknown:
    zone = graph.zone_of(resource.address)
    if zone is not None:
        return zone
    value = plain_value(resource.placement.zone)
    return value if isinstance(value, Unknown) else Unknown.of("zone not known")


def _region(graph: EstimateGraph, resource: Resource) -> str | Unknown:
    region = graph.region_of(resource.address)
    if region is not None:
        return region
    value = plain_value(resource.placement.region)
    return value if isinstance(value, Unknown) else Unknown.of("region not known")


def _resource_rule(
    rule: HiddenRule,
    resource: Resource,
    graph: EstimateGraph,
    usage: UsageMap,
    prices: PriceSource,
    assumed: frozenset[str] = frozenset(),
    month_hours: int = HOURS_PER_MONTH,
) -> list[PricedComponent]:
    region = _region(graph, resource)
    attrs = plain_attributes(resource.attributes)
    keys = sorted({k for c in rule.components for k in c.usage_keys})
    activation: dict[str, Any] = {
        "resource": {
            "type": resource.type,
            "attrs": attrs,
            "zone": _zone(graph, resource),
            "region": region,
            "subnet_count": subnet_count(resource),
        },
        "usage": usage_activation(usage.get(resource.address, {}), keys, resource.address),
        "tables": rule.tables,
        "month_hours": month_hours,
        "priced_on": pricing_day(prices, resource.provider),
    }
    if any(_reads_spec(component) for component in rule.components):
        activation["spec"] = machine_spec(prices, resource, attrs, region)
    figures = usage.get(resource.address, {})
    return _run_rule(
        rule,
        resource.address,
        resource.provider,
        region,
        activation,
        prices,
        resource,
        skip=frozenset(c.id for c in rule.components if c.missing_usage(figures)),
        assumed=assumed,
    )


def _reads_spec(component: CostComponent) -> bool:
    try:
        refs = component_references(component)
    except ExpressionError:  # reported as an unpriced item when the component is priced
        return False
    return any(r == "spec" or r.startswith("spec.") for r in refs)


def _flow_rules(
    flow: Flow,
    graph: EstimateGraph,
    catalog: Catalog,
    prices: PriceSource,
    region_zones: Mapping[str, frozenset[str]],
    sources: dict[str, dict[str, Any]],
    decisions: dict[FlowDecisionKey, tuple[bool, str | None]] | None = None,
) -> list[PricedComponent]:
    source = graph.resources.get(flow.source)
    target = graph.resources.get(flow.target)
    via = graph.resources.get(flow.via) if flow.via is not None else None
    if source is None and target is None and via is None:
        return []
    if source is not None and source.address not in sources:
        sources[source.address] = plain_attributes(source.attributes)
    zones = {
        name: _zone(graph, end) if end is not None else None
        for name, end in (("source_zone", source), ("target_zone", target))
    }
    where = _places(graph, source, target)
    leaves = target is None or (source is not None and target.provider != source.provider)
    crosses, share, share_assumed = (
        (False, 0.0, False)
        if leaves or source is None or target is None
        else _zone_crossing(graph, source, target, zones, region_zones)
    )
    if isinstance(crosses, Unknown) and where["crosses_region"]:
        crosses, share = True, 1.0
    activation: dict[str, Any] = {
        "flow": {
            "bytes_per_month": flow.bytes_per_month,
            **zones,
            "source_type": source.type if source else None,
            "source_attrs": sources[source.address] if source else {},
            "target_type": target.type if target else None,
            "via_type": via.type if via else None,
            "crosses_zone": crosses,
            "cross_zone_share": share,
            "leaves_provider": leaves,
            **where,
        }
    }
    source_type = source.type if source else None
    by_provider: dict[str, Resource] = {}
    for end in (source, target, via):
        if end is not None:
            by_provider.setdefault(end.provider, end)
    out: list[PricedComponent] = []
    for provider, end in by_provider.items():
        region = _region(graph, end)
        for rule in catalog.hidden_rules(provider):
            if rule.scope == "flow" and _applies(rule, source_type):
                out.extend(
                    _run_rule(
                        rule,
                        end.address,
                        provider,
                        region,
                        activation,
                        prices,
                        None,
                        flow,
                        share_assumed,
                        decisions=decisions,
                    )
                )
    return out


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


def _bytes_blind(rule: HiddenRule) -> bool:
    """Whether the rule's conditions ignore the flow's bytes, so a decision can be kept."""
    try:
        refs = cached_expression(rule.when).references
        if rule.unless is not None:
            refs = refs | cached_expression(rule.unless).references
    except ExpressionError:
        return False
    return "flow.bytes_per_month" not in refs and "flow" not in refs


def _run_rule(
    rule: HiddenRule,
    address: str,
    provider: str,
    region: str | Unknown,
    activation: Mapping[str, Any],
    prices: PriceSource,
    resource: Resource | None,
    flow: Flow | None = None,
    zone_assumed: bool = False,
    skip: frozenset[str] = frozenset(),
    decisions: dict[FlowDecisionKey, tuple[bool, str | None]] | None = None,
    assumed: frozenset[str] = frozenset(),
) -> list[PricedComponent]:
    key = (rule.id, flow.source, flow.target, flow.via, flow.assumed) if flow else None
    decision = decisions.get(key) if decisions is not None and key is not None else None
    if decision is None:
        decision = _decide(rule, activation)
        if decisions is not None and key is not None and _bytes_blind(rule):
            decisions[key] = decision
    fires, blocked = decision
    if not fires and blocked is None:
        return []
    out: list[PricedComponent] = []
    for component in rule.components:
        if component.id in skip:
            continue
        try:
            refs = component_references(component) | cached_expression(rule.when).references
        except ExpressionError:
            refs = frozenset()
        sources = (
            mark_assumed(input_sources(refs, resource), assumed)
            if resource is not None
            else _flow_sources(refs, flow, zone_assumed)
        )
        local = dict(activation)
        if component.unit_bytes is not None:
            local["unit_bytes"] = component.unit_bytes
        request = ComponentRequest(
            address=address,
            provider=provider,
            region=region,
            activation=local,
            sources=sources,
            category="hidden",
            rule_id=rule.id,
            flow=flow,
        )
        if blocked is not None:
            out.append(unpriced_component(component, request, blocked))
            continue
        priced = price_component(component, request, prices)
        if priced is not None:
            out.append(priced)
    return out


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
