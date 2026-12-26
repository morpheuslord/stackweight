"""Copy attributes from the resources a resource refers to.

What a resource costs is often written on another one: an autoscaling group names a launch
template and the template names the instance type; an ECS service names a task definition and
that holds the task's size; a read replica takes its engine and storage from its source. The
catalog's link rules (:class:`~stackweight.catalog.schema.LinkRule`) say which attribute comes
from where, and :func:`apply_links` fills it in, marked as derived.

An attribute the code sets is never replaced. A target that does not set the attribute leaves
it unset, so a provider default can still apply; a target whose value is not known makes it
unknown with that reason.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final

from stackweight.catalog.activation import plain_attributes
from stackweight.catalog.defaults import apply_defaults
from stackweight.catalog.filters import cached_expression
from stackweight.catalog.loader import Catalog
from stackweight.catalog.schema import LinkRule
from stackweight.expr import ExpressionError
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source, Unknown

__all__ = ["apply_links"]

_MAX_CHAIN: Final = 4
"""Longest chain followed, such as a node group's template or a replica of a replica."""


_LOOKED_UP: Final = frozenset({"aws_ami", "aws_ssm_parameter"})
"""Types whose data source says something by the name it is looked up by."""


def apply_links(
    resources: Mapping[str, Resource], edges: Iterable[Edge], catalog: Catalog
) -> dict[str, Resource]:
    """Return ``resources`` with the attributes the catalog's link rules fill in.

    Args:
        resources: Resources by address, without provider defaults.
        edges: The parsed stack's edges; only references are followed.
        catalog: The catalog holding the link rules.
    """
    wanted = {
        address
        for address, resource in resources.items()
        if resource.mode == "managed" and catalog.links(resource.type)
    }
    if not wanted:
        return dict(resources)
    references: dict[tuple[str, str], list[str]] = {}
    users: dict[tuple[str, str], list[str]] = {}
    for edge in edges:
        if edge.kind is not EdgeKind.REFERENCE or not edge.attribute:
            continue
        if edge.source in wanted:
            references.setdefault((edge.source, edge.attribute), []).append(edge.target)
        if edge.target in wanted:
            users.setdefault((edge.target, edge.attribute), []).append(edge.source)
    walk = _Walk(dict(resources), references, users, catalog, wanted)
    for address in list(resources):
        walk.fill(address)
    return walk.resources


@dataclass
class _Walk:
    """Fills each resource after the ones it refers to, so a chain carries the first value."""

    resources: dict[str, Resource]
    references: Mapping[tuple[str, str], list[str]]
    users: Mapping[tuple[str, str], list[str]]
    catalog: Catalog
    waiting: set[str]

    def fill(self, address: str, depth: int = 0) -> None:
        if address not in self.waiting or depth > _MAX_CHAIN:
            return
        self.waiting.discard(address)  # before going on, so a circle of references ends
        resource = self.resources[address]
        found: dict[str, AttrValue] = {}
        for rule in self.catalog.links(resource.type):
            if rule.attribute in resource.attributes or rule.attribute in found:
                continue
            if not resource.attributes.keys().isdisjoint(rule.unless):
                continue
            for name in _targets(address, rule, self.users if rule.reverse else self.references):
                target = self.resources.get(name)
                if target is None or target.type != rule.target:
                    continue
                if target.mode != "managed" and target.type not in _LOOKED_UP:
                    continue
                self.fill(name, depth + 1)
                value = _value(rule, apply_defaults(self.resources[name], self.catalog))
                if value is not None:
                    found[rule.attribute] = value
                    break
        if found:
            attributes = {**resource.attributes, **found}
            self.resources[address] = resource.model_copy(update={"attributes": attributes})


def _targets(
    address: str, rule: LinkRule, references: Mapping[tuple[str, str], list[str]]
) -> list[str]:
    return [t for name in rule.via for t in references.get((address, name), ())]


_WHOLE_ATTRIBUTE: Final = re.compile(r"attrs\.([A-Za-z_][A-Za-z0-9_]*)")


def _value(rule: LinkRule, target: Resource) -> AttrValue | None:
    whole = _WHOLE_ATTRIBUTE.fullmatch(rule.value)
    if whole is not None:
        found = target.attributes.get(whole.group(1))
        # A block with one part that is not known keeps the parts that are.
        if found is not None and found.is_unknown and found.value is not None:
            reason = f"{found.reason} on {target.address}"
            return found.model_copy(update={"reason": reason})
    try:
        value = cached_expression(rule.value).evaluate(
            {"attrs": plain_attributes(target.attributes)}
        )
    except ExpressionError:
        return None  # the target does not set what the rule reads
    if isinstance(value, Unknown):
        return AttrValue.unknown(f"{value.reason_text()} on {target.address}")
    return None if value is None else AttrValue(value=value, source=Source.DERIVED)
