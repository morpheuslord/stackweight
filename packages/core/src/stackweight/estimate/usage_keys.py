"""Which usage figures a resource takes, so that a misspelled one is not lost in silence.

A figure reaches the total when a charge of the resource reads it, or when the estimate works
another figure out from it. Any other key changes nothing, which a person has to hear.
"""

from __future__ import annotations

import difflib
from collections.abc import Iterable, Iterator, Mapping
from typing import Final

from stackweight.catalog.loader import Catalog
from stackweight.catalog.schema import CostComponent
from stackweight.estimate import derived
from stackweight.models.resource import Resource

__all__ = ["keys_taken", "unknown_keys"]

_WORKED_FROM: Final = frozenset(
    {
        derived.CHANGED_KEY,
        derived.DURATION_KEY,
        derived.GROWTH_KEY,
        derived.HOME_SHARE_KEY,
        derived.LB_REQUESTS_KEY,
        derived.LCU_KEY,
        derived.NEW_CONNECTIONS_KEY,
        derived.RULES_KEY,
        derived.SERVING_KEY,
    }
)
"""Figures the estimate reads itself, before any charge does."""
_CLOSE: Final = 0.75


def _read(components: Iterable[CostComponent]) -> Iterator[str]:
    for component in components:
        yield from component.usage_keys
        yield from component.optional_usage_keys


def keys_taken(resource: Resource, catalog: Catalog) -> frozenset[str] | None:
    """Return the usage figures that charges of a resource read, or ``None`` when unknown.

    What a Kubernetes object uses is priced as nodes, by rules of their own, so its keys are
    not known here.
    """
    model = catalog.cost_model(resource.type)
    if resource.provider == "kubernetes" or model is None:
        return None
    found = set(_read(model.components))
    found.update(m.usage_key for m in catalog.usage_mappings(resource.type))
    found.update(r.usage_key for r in catalog.usage_assumptions(resource.type))
    for scope in ("resource", "flow"):
        for rule in catalog.hidden_rules_for(resource.provider, scope, resource.type):
            found.update(_read(rule.components))
    return frozenset(found)


def unknown_keys(
    address: str, figures: Mapping[str, object], resource: Resource, catalog: Catalog
) -> Iterator[tuple[str, str]]:
    """Yield each figure that changes nothing, and what to tell the person about it."""
    taken = keys_taken(resource, catalog)
    if taken is None:
        return
    for key in figures:
        if key in taken or key in _WORKED_FROM:
            continue
        near = difflib.get_close_matches(key, sorted(taken), n=1, cutoff=_CLOSE)
        if near:
            hint = f"did you mean {near[0]}?"
        elif taken:
            hint = f"it takes {', '.join(sorted(taken))}"
        else:
            hint = "its charges do not depend on use"
        yield key, f"no charge of {address} reads the usage figure {key}; {hint}"
