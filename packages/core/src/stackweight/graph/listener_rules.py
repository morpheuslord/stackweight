"""Count the listener rules an application load balancer checks a request against.

AWS bills rule evaluations above the first ten rules, so the estimate needs to know how many
rules a load balancer has. The code writes them the other way round: a rule names its listener
and the listener names its load balancer. A request reaches one listener, so the count is that
of the listener with the most rules.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Final

from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source

__all__ = ["LISTENER_RULES", "count_listener_rules"]

LISTENER_RULES: Final = "listener_rule_count"
"""The attribute the count is kept under on ``aws_lb``."""


def count_listener_rules(
    resources: Mapping[str, Resource], edges: Iterable[Edge]
) -> dict[str, Resource]:
    """Return ``resources`` with the rule count on every load balancer that has rules."""
    balancer_of: dict[str, str] = {}
    listener_of: dict[str, str] = {}
    for edge in edges:
        if edge.kind is not EdgeKind.REFERENCE:
            continue
        source, target = resources.get(edge.source), resources.get(edge.target)
        if source is None or target is None:
            continue
        if source.type == "aws_lb_listener" and target.type == "aws_lb":
            balancer_of[edge.source] = edge.target
        elif source.type == "aws_lb_listener_rule" and target.type == "aws_lb_listener":
            listener_of[edge.source] = edge.target
    counts = Counter(listener_of.values())
    for listener in balancer_of:  # an Ansible listener holds its rules
        held = resources[listener].attributes.get("rule")
        if held is not None and isinstance(held.value, list):
            counts[listener] += len(held.value)
    busiest: dict[str, int] = {}
    for listener, rules in counts.items():
        balancer = balancer_of.get(listener)
        if balancer is not None and rules:
            busiest[balancer] = max(rules, busiest.get(balancer, 0))
    out = dict(resources)
    for address, rules in busiest.items():
        count = AttrValue(value=rules, source=Source.DERIVED)
        resource = out[address]
        out[address] = resource.model_copy(
            update={"attributes": {**resource.attributes, LISTENER_RULES: count}}
        )
    return out
