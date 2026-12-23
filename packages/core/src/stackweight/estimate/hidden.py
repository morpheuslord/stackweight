"""Hidden-cost rules: line items that configuration or topology implies.

Resource-scope rules run once per managed resource whose type the rule names, except
derived resources whose cost the parent carries: the parent's rules already count them. Their
expressions read ``resource`` (``type``, ``attrs`` as plain values, ``zone``, ``region``,
``subnet_count``),
``usage`` (the resource's usage figures) and ``unit_bytes``.

Flow-scope rules run once per data flow whose source type the rule names (or every flow for
``"*"``). Their expressions read ``flow``: ``bytes_per_month``, ``source_zone``,
``target_zone``, ``source_type``, ``target_type``, ``via_type`` (``null`` for an end that is
not a resource in the stack, such as ``internet``), ``crosses_zone`` (both ends are resources
in different zones; unknown when either zone is not known) and ``leaves_provider`` (the
target is outside the stack or with another provider).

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
from stackweight.catalog.schema import HiddenRule
from stackweight.estimate.components import (
    ComponentRequest,
    PricedComponent,
    component_references,
    price_component,
    unpriced_component,
)
from stackweight.estimate.inputs import (
    EstimateGraph,
    input_sources,
    usage_activation,
)
from stackweight.estimate.memo import PricingMemo, usage_key
from stackweight.estimate.model import Flow, LineItem, UnpricedReason, UsageMap
from stackweight.expr import ExpressionError
from stackweight.models.resource import Resource
from stackweight.models.values import Source, Unknown
from stackweight.pricing.source import PriceSource

__all__ = ["hidden_components", "hidden_line_items"]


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
) -> list[PricedComponent]:
    """Like :func:`hidden_line_items`, keeping what the engine needs for totals and range.

    ``memo`` keeps resource-scope items between estimates of the same graph (see
    :class:`~stackweight.estimate.memo.PricingMemo`).
    """
    out: list[PricedComponent] = []
    for address in sorted(graph.resources):
        resource = graph.resources[address]
        if resource.mode == "data" or address in excluded:
            continue
        if cost_carrier(resource, graph.resources, catalog) is not None:
            continue
        key = usage_key(address, usage.get(address, {})) if memo is not None else None
        for rule in catalog.hidden_rules(resource.provider):
            if rule.scope != "resource" or not _applies(rule, resource.type):
                continue
            if memo is None or key is None:
                out.extend(_resource_rule(rule, resource, graph, usage, prices))
                continue
            found = memo.hidden.get((rule.id, key))
            if found is None:
                found = _resource_rule(rule, resource, graph, usage, prices)
                memo.hidden[(rule.id, key)] = found
            out.extend(found)
    for flow in flows:
        if {flow.source, flow.target, flow.via} & excluded:
            continue
        out.extend(_flow_rules(flow, graph, catalog, prices))
    return out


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
) -> list[PricedComponent]:
    region = _region(graph, resource)
    keys = sorted({k for c in rule.components for k in c.usage_keys})
    activation: dict[str, Any] = {
        "resource": {
            "type": resource.type,
            "attrs": plain_attributes(resource.attributes),
            "zone": _zone(graph, resource),
            "region": region,
            "subnet_count": subnet_count(resource),
        },
        "usage": usage_activation(usage.get(resource.address, {}), keys, resource.address),
    }
    return _run_rule(
        rule, resource.address, resource.provider, region, activation, prices, resource
    )


def _flow_rules(
    flow: Flow, graph: EstimateGraph, catalog: Catalog, prices: PriceSource
) -> list[PricedComponent]:
    source = graph.resources.get(flow.source)
    target = graph.resources.get(flow.target)
    via = graph.resources.get(flow.via) if flow.via is not None else None
    anchor = source or target or via
    if anchor is None:
        return []
    zones = {
        name: _zone(graph, end) if end is not None else None
        for name, end in (("source_zone", source), ("target_zone", target))
    }
    crosses: bool | Unknown = False
    if source is not None and target is not None:
        a, b = zones["source_zone"], zones["target_zone"]
        unknowns = [z for z in (a, b) if isinstance(z, Unknown)]
        if unknowns:
            crosses = unknowns[0] if len(unknowns) == 1 else unknowns[0].merge(unknowns[1])
        else:
            crosses = a != b
    leaves = target is None or (source is not None and target.provider != source.provider)
    activation: dict[str, Any] = {
        "flow": {
            "bytes_per_month": flow.bytes_per_month,
            **zones,
            "source_type": source.type if source else None,
            "target_type": target.type if target else None,
            "via_type": via.type if via else None,
            "crosses_zone": crosses,
            "leaves_provider": leaves,
        }
    }
    region = _region(graph, anchor)
    source_type = source.type if source else None
    out: list[PricedComponent] = []
    for rule in catalog.hidden_rules(anchor.provider):
        if rule.scope == "flow" and _applies(rule, source_type):
            out.extend(
                _run_rule(
                    rule, anchor.address, anchor.provider, region, activation, prices, None, flow
                )
            )
    return out


def _rules_out(unless: str, condition: Mapping[str, Any]) -> bool:
    """Whether a rule's ``unless`` is true; an unknown value or a failure leaves it to ``when``."""
    try:
        return cached_expression(unless).evaluate(condition) is True
    except ExpressionError:
        return False


def _run_rule(
    rule: HiddenRule,
    address: str,
    provider: str,
    region: str | Unknown,
    activation: Mapping[str, Any],
    prices: PriceSource,
    resource: Resource | None,
    flow: Flow | None = None,
) -> list[PricedComponent]:
    blocked: str | None = None
    condition = dict(activation)
    unit_bytes = next((c.unit_bytes for c in rule.components if c.unit_bytes is not None), None)
    if unit_bytes is not None:
        # A condition may compare a byte figure in its components' unit.
        condition["unit_bytes"] = unit_bytes
    if rule.unless is not None and _rules_out(rule.unless, condition):
        return []
    try:
        fires = cached_expression(rule.when).evaluate(condition)
    except ExpressionError as exc:
        blocked = f"{UnpricedReason.EXPRESSION_FAILED.value}: {exc}"
    else:
        if isinstance(fires, Unknown):
            blocked = f"{UnpricedReason.UNKNOWN_INPUT.value}: {fires.reason_text()}"
        elif fires is not True:
            return []
    out: list[PricedComponent] = []
    for component in rule.components:
        try:
            refs = component_references(component) | cached_expression(rule.when).references
        except ExpressionError:
            refs = frozenset()
        sources = input_sources(refs, resource) if resource is not None else _flow_sources(refs)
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


def _flow_sources(references: frozenset[str]) -> dict[str, Source]:
    """Flow-scope rules read the flow's bytes, which come from the load engine's usage."""
    if "flow.bytes_per_month" in references or "flow" in references:
        return {"flow.bytes_per_month": Source.USAGE}
    return {}
