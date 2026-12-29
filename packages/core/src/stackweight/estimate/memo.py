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

from stackweight.catalog.schema import HiddenRule
from stackweight.estimate.account import AccountCredit, Allowances
from stackweight.estimate.components import Outcomes, PricedComponent
from stackweight.estimate.derived import UsageTargets
from stackweight.estimate.inputs import EstimateGraph, ResourceFacts
from stackweight.estimate.model import ResourceState
from stackweight.estimate.worked_out import StackFacts
from stackweight.kubernetes.fitting import Fitter
from stackweight.models.resource import Resource
from stackweight.models.values import Unknown

__all__ = ["FlowFacts", "FlowKey", "FlowRule", "PricingMemo", "UsageKey", "usage_key"]

type UsageKey = tuple[str, tuple[tuple[str, str], ...]]
type PricedResource = tuple[ResourceState, str | None, list[PricedComponent]]
type FlowKey = tuple[str, str, str | None, bool]
"""A flow without its bytes: source, target, via, assumed."""
type Decision = tuple[bool, str | None]
"""Whether a flow-scope rule fires, or why that cannot be told."""


def usage_key(
    address: str, figures: Mapping[str, float | Unknown], assumed: Iterable[str] = ()
) -> UsageKey:
    """Return a key for one resource and its usage figures, and which of them are assumed."""
    if not figures and not assumed:
        return address, ()
    marks = tuple(sorted((k, "assumed") for k in assumed))
    return address, tuple(sorted((k, repr(v)) for k, v in figures.items())) + marks


@dataclass(slots=True)
class FlowRule:
    """A flow-scope rule that may fire for a flow.

    Attributes:
        rule: The rule.
        end: The end of the flow whose provider charges.
        region: That end's region; for the charge of a gateway in between, the gateway's.
        decision: Whether it fires, and why that cannot be told; ``None`` when it depends on
            the flow's bytes and is decided at every point.
    """

    rule: HiddenRule
    end: Resource
    region: str | Unknown
    decision: Decision | None


@dataclass(slots=True)
class FlowFacts:
    """What flow-scope rules read of a flow apart from its bytes.

    Attributes:
        values: The flow as expressions read it, without ``bytes_per_month``.
        share_assumed: Whether the share that crosses zones is an assumption.
        rules: The rules that may fire.
    """

    values: dict[str, Any]
    share_assumed: bool
    rules: list[FlowRule]


@dataclass(slots=True)
class PricingMemo:
    """Priced resources and resource-scope hidden-cost items, by :func:`usage_key`.

    ``whole`` keeps what depends on the stack as a whole: its free allowances, plan fees and
    plan credits. ``targets`` are the resources whose usage may be derived, ``stack_facts`` what
    the rules for figures nobody gave read of the stack.
    ``facts`` keeps what expressions read of each resource, ``region_zones`` the zones the
    graph uses per region, read by cross-zone rules, and ``flows`` what flow-scope rules read
    of each flow (a sweep point changes only its bytes). ``decisions`` keeps, by provider and
    those values without the source's attributes, the provider's flow-scope rules and which of
    them fire; ``None`` marks a rule that reads more than that. ``outcomes`` depends on no graph, so
    :meth:`for_another_graph` keeps it. ``fitter`` is what fits Kubernetes pods onto nodes, with
    the packings it has worked out.

    Use one memo only for estimates of the same graph, catalog, prices, excluded
    addresses and month length.
    """

    outcomes: Outcomes = field(default_factory=Outcomes)
    resources: dict[UsageKey, PricedResource] = field(default_factory=dict)
    hidden: dict[UsageKey, list[PricedComponent]] = field(default_factory=dict)
    facts: dict[str, ResourceFacts] = field(default_factory=dict)
    whole: tuple[Allowances, list[PricedComponent], list[AccountCredit]] | None = None
    targets: UsageTargets | None = None
    stack_facts: StackFacts | None = None
    region_zones: dict[str, frozenset[str]] | None = None
    fitter: Fitter | None = None
    keys: dict[str, tuple[Mapping[str, float | Unknown], frozenset[str], UsageKey]] = field(
        default_factory=dict
    )
    flows: dict[FlowKey, FlowFacts] = field(default_factory=dict)
    decisions: dict[tuple[str, tuple[object, ...]], list[tuple[HiddenRule, Decision | None]]] = (
        field(default_factory=dict)
    )

    def key_of(
        self, address: str, figures: Mapping[str, float | Unknown], assumed: frozenset[str]
    ) -> UsageKey:
        """Return :func:`usage_key`, made once for a mapping that comes back at each point."""
        last = self.keys.get(address)
        if last is not None and last[0] is figures and last[1] == assumed:
            return last[2]
        key = usage_key(address, figures, assumed)
        self.keys[address] = figures, assumed, key
        return key

    def for_another_graph(self) -> PricingMemo:
        """Return a memo for another graph priced with the same catalog, prices and month."""
        return PricingMemo(outcomes=self.outcomes)

    def targets_in(self, graph: EstimateGraph) -> UsageTargets:
        """Return the resources whose usage may be derived."""
        if self.targets is None:
            self.targets = UsageTargets(graph)
        return self.targets

    def facts_of(self, resource: Resource, graph: EstimateGraph) -> ResourceFacts:
        """Return what expressions read of ``resource``, which may be a changed copy."""
        found = self.facts.get(resource.address)
        if found is None or found.resource is not resource:
            found = ResourceFacts(resource, graph)
            self.facts[resource.address] = found
        return found
