"""Fill attributes the code leaves unset with the provider's documented defaults.

A default only fills an attribute that is absent or null, which is how a module passes on an
argument its caller left out. Values from code, variables or overrides
are never replaced, and an attribute that is present but unknown stays unknown: the default
would be a guess about a value the code does set.

Nested block arguments are stored under dotted names (``root_block_device.volume_size``) so
their provenance stays separate from the block written in code; see
:mod:`stackweight.catalog.activation`. A nested default is absent when the dotted name is
missing and the first block written in code does not set the key.

Rules for one attribute are tried in file order and the first whose ``when`` is true applies.
When no rule applies but one depends on an unknown, the attribute becomes unknown with that
reason, so the gap shows in the unknowns list instead of vanishing.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from stackweight.catalog.activation import placement_values, plain_attributes, plain_value
from stackweight.catalog.filters import cached_expression
from stackweight.catalog.loader import Catalog
from stackweight.catalog.schema import DefaultRule
from stackweight.expr import ExpressionError
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Source, Unknown

__all__ = ["apply_defaults"]

_ABSENT: Final = object()


def apply_defaults(resource: Resource, catalog: Catalog) -> Resource:
    """Return ``resource`` with the catalog's provider defaults filled in.

    Args:
        resource: A resource from a parsed stack. Data sources are returned unchanged.
        catalog: The catalog holding the default rules.

    Returns:
        A copy with defaults added, or ``resource`` itself when nothing was added.
    """
    rules = catalog.defaults(resource.type)
    if resource.mode != "managed" or not rules:
        return resource
    attributes = dict(resource.attributes)
    by_attribute: dict[str, list[DefaultRule]] = {}
    for rule in rules:
        by_attribute.setdefault(rule.attribute, []).append(rule)
    conditions = _Conditions(resource, attributes)
    added = False
    for name, candidates in by_attribute.items():
        if not _absent(name, attributes):
            continue
        value = _choose(name, candidates, conditions)
        if value is not None:
            attributes[name] = value
            conditions.changed.add(name.split(".", 1)[0])
            added = True
    if not added:
        return resource
    return resource.model_copy(update={"attributes": attributes})


class _Conditions:
    """Evaluates conditions against a resource whose attributes are being filled in.

    A condition sees the defaults added before it. The resource's plain values are worked out
    again only when a condition reads an attribute that changed since they were.
    """

    def __init__(self, resource: Resource, attributes: Mapping[str, AttrValue]) -> None:
        self._place = placement_values(resource)
        self._attributes = attributes
        self._activation: dict[str, object] | None = None
        self.changed: set[str] = set()

    def evaluate(self, source: str) -> JSONValue | Unknown:
        """Evaluate a CEL condition.

        Raises:
            ExpressionError: When it does not compile or fails.
        """
        condition = cached_expression(source)
        if self._activation is None or (self.changed and self._outdated(condition.references)):
            self._activation = {"attrs": plain_attributes(self._attributes), **self._place}
            self.changed.clear()
        return condition.evaluate(self._activation)

    def _outdated(self, references: frozenset[str]) -> bool:
        return any(
            ref == "attrs" or (ref.startswith("attrs.") and ref.split(".")[1] in self.changed)
            for ref in references
        )


def _absent(name: str, attributes: Mapping[str, AttrValue]) -> bool:
    if name in attributes:
        return _is_null(attributes[name])
    head, *rest = name.split(".")
    if not rest:
        return True
    block = attributes.get(head)
    if block is None or _is_null(block):
        return True
    # A block with one part that is not known (the id of a network, say) is marked unknown as a
    # whole; the rest of it can still be read, and what it leaves out has its default.
    return _lookup(plain_value(block), rest) is _ABSENT


def _is_null(value: AttrValue) -> bool:
    return not value.is_unknown and value.value is None


def _lookup(value: object, path: list[str]) -> object:
    for key in path:
        if isinstance(value, list):
            if not value:
                return _ABSENT
            value = value[0]
        if isinstance(value, dict):
            if value.get(key) is None:
                return _ABSENT
            value = value[key]
        elif isinstance(value, Unknown):
            return value
        else:
            return _ABSENT
    return value


def _choose(name: str, rules: list[DefaultRule], conditions: _Conditions) -> AttrValue | None:
    unknown: Unknown | None = None
    for rule in rules:
        outcome = _condition(rule, conditions)
        if isinstance(outcome, Unknown):
            unknown = outcome if unknown is None else unknown.merge(outcome)
        elif outcome:
            return _value(rule)
    if unknown is None:
        return None
    reason = f"provider default for {name} depends on: {unknown.reason_text()}"
    return AttrValue.unknown(reason)


def _condition(rule: DefaultRule, conditions: _Conditions) -> bool | Unknown:
    if rule.when is None:
        return True
    try:
        result = conditions.evaluate(rule.when)
    except ExpressionError as e:
        return Unknown.of(f"catalog condition {rule.when!r} failed: {e.message}")
    if isinstance(result, Unknown):
        return result
    return result is True


def _value(rule: DefaultRule) -> AttrValue:
    if rule.source == "assumed":
        return AttrValue(value=rule.value, source=Source.ASSUMED, reason=rule.reason)
    return AttrValue(value=rule.value, source=Source.DEFAULT)
