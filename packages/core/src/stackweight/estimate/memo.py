"""Priced parts kept between estimates of one graph, so a sweep does not price them again.

A resource's cost model and its resource-scope hidden-cost rules read only the resource, its
place in the graph and its own usage figures. Within estimates of one graph under one set of
excluded addresses (the points of a load sweep), a resource whose usage figures did not
change gives the same line items, so they are kept by address and figures.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from stackweight.estimate.components import PricedComponent
from stackweight.estimate.model import ResourceState
from stackweight.kubernetes.fitting import Fitter
from stackweight.models.values import Unknown

__all__ = ["FlowDecisionKey", "PricingMemo", "usage_key"]

type UsageKey = tuple[str, tuple[tuple[str, str], ...]]
type PricedResource = tuple[ResourceState, str | None, list[PricedComponent]]
type FlowDecisionKey = tuple[str, str, str, str | None, bool]
"""A flow-scope rule and the flow it decided: rule id, source, target, via, assumed."""


def usage_key(
    address: str, figures: Mapping[str, float | Unknown], assumed: Iterable[str] = ()
) -> UsageKey:
    """Return a key for one resource and its usage figures, and which of them are assumed."""
    marks = tuple(sorted((k, "assumed") for k in assumed))
    return address, tuple(sorted((k, repr(v)) for k, v in figures.items())) + marks


@dataclass(slots=True)
class PricingMemo:
    """Priced resources and resource-scope hidden-cost items, by :func:`usage_key`.

    ``region_zones`` keeps the zones the graph uses per region, read by cross-zone rules;
    ``flow_decisions`` whether each flow-scope rule fires for a flow, when its conditions do
    not read the flow's bytes (a sweep point changes only the bytes); ``flow_sources`` the plain
    attributes of each flow's source; ``fitter`` is what fits Kubernetes pods onto nodes, with
    the packings it has worked out.

    Use one memo only for estimates of the same graph, catalog, prices, excluded
    addresses and month length.
    """

    resources: dict[UsageKey, PricedResource] = field(default_factory=dict)
    hidden: dict[tuple[str, UsageKey], list[PricedComponent]] = field(default_factory=dict)
    region_zones: dict[str, frozenset[str]] | None = None
    flow_decisions: dict[FlowDecisionKey, tuple[bool, str | None]] = field(default_factory=dict)
    flow_sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    fitter: Fitter | None = None
