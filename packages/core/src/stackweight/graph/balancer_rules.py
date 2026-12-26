"""Count the rules of an Azure load balancer.

A Standard load balancer is charged by the hour for its load balancing and outbound rules: the
first five together, then each one. Without a rule there is no hourly charge. The code writes
them the other way round, as a rule names its load balancer, so the count is taken here.
Inbound NAT rules do not count.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Final

from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source

__all__ = ["LB_RULES", "count_balancer_rules"]

LB_RULES: Final = "lb_rule_count"
"""The attribute the count is kept under on ``azurerm_lb``."""

_RULE_TYPES: Final = frozenset({"azurerm_lb_rule", "azurerm_lb_outbound_rule"})
_HELD: Final = "load_balancing_rules"
"""Rules written inside the load balancer, as Ansible does."""


def count_balancer_rules(
    resources: Mapping[str, Resource], edges: Iterable[Edge]
) -> dict[str, Resource]:
    """Return ``resources`` with the rule count on every Azure load balancer in the code."""
    rules: dict[str, set[str]] = {a: set() for a, r in resources.items() if r.type == "azurerm_lb"}
    if not rules:
        return dict(resources)
    for edge in edges:
        if edge.kind is not EdgeKind.REFERENCE or edge.target not in rules:
            continue
        source = resources.get(edge.source)
        if source is not None and source.type in _RULE_TYPES:
            rules[edge.target].add(edge.source)
    out = dict(resources)
    for address, found in rules.items():
        resource = out[address]
        held = resource.attributes.get(_HELD)
        inside = held.value if held is not None else None
        count = AttrValue(
            value=len(found) + (len(inside) if isinstance(inside, list) else 0),
            source=Source.DERIVED,
        )
        if held is not None and held.is_unknown:
            count = held
        out[address] = resource.model_copy(
            update={"attributes": {**resource.attributes, LB_RULES: count}}
        )
    return out
