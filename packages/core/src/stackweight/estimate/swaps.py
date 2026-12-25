"""Settings that cost less for the same work, found by pricing the resource again.

The catalog's ``swaps.yaml`` lists changes that keep what a resource does: the Valkey engine on
the same cache nodes, a gp3 volume instead of gp2, an engine version still in standard support.
Each is offered only when the resource, priced again with the change, costs less. The offers are
alternatives like the flat-rate plans: next to the estimate, never in its totals.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from typing import Any

from stackweight.catalog import Catalog
from stackweight.catalog.defaults import apply_defaults
from stackweight.catalog.filters import cached_expression
from stackweight.catalog.schema import SwapRule
from stackweight.estimate.model import ZERO, Alternative, LineItem
from stackweight.expr import ExpressionError
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Source

__all__ = ["Reprice", "swaps", "with_settings"]

type Reprice = Callable[[Resource], Sequence[LineItem]]
"""Prices one resource, its hidden charges included."""


def swaps(
    resource: Resource,
    attrs: Mapping[str, Any],
    catalog: Catalog,
    priced_on: str,
    reprice: Reprice,
) -> list[Alternative]:
    """Return the cheaper settings of ``resource``, each with what it saves.

    ``attrs`` are its attributes as plain values.
    """
    rules = catalog.swaps(resource.type)
    if not rules or resource.derived_from is not None:  # its parent carries the setting
        return []
    activation = {
        "attrs": attrs,
        "tables": catalog.tables(resource.provider),
        "priced_on": priced_on,
    }
    possible = [rule for rule in rules if _applies(rule, activation)]
    if not possible:
        return []
    now = _costs(reprice(resource))
    out: list[Alternative] = []
    for rule in possible:
        after = _costs(reprice(apply_defaults(with_settings(resource, rule.set), catalog)))
        changed = sorted(
            k for k in now.keys() | after.keys() if now.get(k, ZERO) != after.get(k, ZERO)
        )
        before = [now.get(k, ZERO) for k in changed]
        then = [after.get(k, ZERO) for k in changed]
        if None in before or None in then:
            continue
        before_usd = sum((c for c in before if c is not None), ZERO)
        after_usd = sum((c for c in then if c is not None), ZERO)
        if after_usd >= before_usd:
            continue
        out.append(
            Alternative(
                id=rule.id,
                address=resource.address,
                title=rule.title,
                monthly_usd=after_usd,
                replaces_usd=before_usd,
                saving_usd=before_usd - after_usd,
                replaces=[k for k in changed if k in now],
                explanation=rule.explanation,
                reference=str(rule.reference),
            )
        )
    return out


def with_settings(resource: Resource, settings: Mapping[str, JSONValue]) -> Resource:
    """Return ``resource`` with ``settings`` in place of what its code or defaults say.

    A dotted name is a path into the first of a nested block; ``None`` takes the attribute out.
    """
    attributes = dict(resource.attributes)
    for name, value in settings.items():
        block, _, inner = name.partition(".")
        parent = attributes.get(block)
        if inner and parent is not None and isinstance(parent.value, list) and parent.value:
            nested: list[Any] = copy.deepcopy(parent.value)
            if isinstance(nested[0], dict):
                nested[0][inner] = value
                attributes[block] = parent.model_copy(update={"value": nested})
                attributes.pop(name, None)
                continue
        if value is None:
            attributes.pop(name, None)
        else:
            attributes[name] = AttrValue(value=value, source=Source.CODE)
    return resource.model_copy(update={"attributes": attributes})


def _applies(rule: SwapRule, activation: Mapping[str, Any]) -> bool:
    try:
        return cached_expression(rule.when).evaluate(activation) is True
    except ExpressionError:
        return False


def _costs(items: Sequence[LineItem]) -> dict[str, Decimal | None]:
    """Return the cost per component; ``None`` for one without a price."""
    out: dict[str, Decimal | None] = {}
    for item in items:
        so_far = out.get(item.component_id, ZERO)
        if item.monthly_usd is None or so_far is None:
            out[item.component_id] = None
        else:
            out[item.component_id] = so_far + item.monthly_usd
    return out
