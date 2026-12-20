"""The interface between the server and the evaluation engines, and its estimate-only form.

The server calls a :class:`ScenarioEvaluator`. :class:`EstimateOnlyEvaluator` applies the
scenario and runs the estimate engine with no usage figures. When the core evaluator facade
(load engine, usage for pricing, sweep) is available, an implementation of the same protocol
wraps it and the server code does not change: ``engine_id`` changes, so cached evaluations
from the estimate-only engine are not reused.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable, Mapping
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict

from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate, ResourceState
from stackweight.graph.build import build_graph
from stackweight.models.parsed_stack import ParsedStack
from stackweight.pricing.source import PriceSource
from stackweight.version import __version__
from stackweight_server.evaluation.scenario import ScenarioSpec, apply_changes

UNKNOWN_TYPE = "unknown_type"
"""Reason given to resources whose type the catalog does not know."""


class EvaluationOutput(BaseModel):
    """What one evaluation produced.

    Attributes:
        estimate: The cost estimate.
        load: The load result, or ``None`` when the engine has no load engine.
        sweep: The load sweep, when requested and supported.
        notes: Plain-language notes on what the evaluation could not do.
    """

    model_config = ConfigDict(extra="forbid")

    estimate: Estimate
    load: dict[str, Any] | None = None
    sweep: dict[str, Any] | None = None
    notes: list[str] = []


class ScenarioEvaluator(Protocol):
    """Evaluates a scenario on a parsed stack."""

    @property
    def engine_id(self) -> str:
        """Names the engine and its version; part of every input hash."""
        ...

    @property
    def supports_sweep(self) -> bool:
        """Whether ``with_sweep=True`` produces a sweep."""
        ...

    def snapshot_ids(self, providers: Iterable[str]) -> dict[str, str]:
        """Return the price snapshot id that answers each provider's queries."""
        ...

    def evaluate(
        self,
        stack: ParsedStack,
        scenario: ScenarioSpec,
        adjustments: PricingAdjustments,
        *,
        with_sweep: bool,
    ) -> EvaluationOutput:
        """Evaluate ``scenario`` on ``stack`` with the given pricing adjustments."""
        ...


class EstimateOnlyEvaluator:
    """Applies a scenario and estimates its cost, without load figures.

    Usage-based components stay unpriced with an unknown-input reason, because only the
    load engine produces usage.

    Args:
        catalog: The catalog.
        prices: The price source.
    """

    supports_sweep = False

    def __init__(self, catalog: Catalog, prices: PriceSource) -> None:
        """Keep the collaborators."""
        self._catalog = catalog
        self._prices = prices
        self._engine = EstimateEngine(catalog, prices)

    @property
    def engine_id(self) -> str:
        """``estimate-only/<core version>``."""
        return f"estimate-only/{__version__}"

    def snapshot_ids(self, providers: Iterable[str]) -> dict[str, str]:
        """Return the snapshot id of each provider from the price source."""
        return {p: self._prices.snapshot_id(p) for p in sorted(set(providers))}

    def evaluate(
        self,
        stack: ParsedStack,
        scenario: ScenarioSpec,
        adjustments: PricingAdjustments,
        *,
        with_sweep: bool,
    ) -> EvaluationOutput:
        """Apply the scenario, build the graph and estimate it."""
        changed, excluded = apply_changes(stack, scenario)
        graph = build_graph(changed, self._catalog)
        estimate = self._engine.estimate(graph, {}, adjustments, excluded=excluded)
        estimate = mark_unknown_types(estimate, changed, self._catalog)
        notes = ["Load figures are not available yet; usage-based costs are not priced."]
        if with_sweep:
            notes.append("A load sweep needs the load engine and was not computed.")
        return EvaluationOutput(estimate=estimate, notes=notes)


def mark_unknown_types(estimate: Estimate, stack: ParsedStack, catalog: Catalog) -> Estimate:
    """Mark resources of types the catalog does not know as unpriced with ``unknown_type``.

    Agent payloads are untrusted, so the server lists each type the catalog does not know
    as an ``unknown_type`` warning when it accepts one. Only stacks carrying such warnings are
    changed here: the type is kept for the diagram but never trusted for pricing.
    """
    if not any(w.code == UNKNOWN_TYPE for w in stack.warnings):
        return estimate
    known = catalog.known_types()
    states = dict(estimate.resource_states)
    reasons = dict(estimate.resource_reasons)
    changed = False
    for resource in stack.resources:
        if resource.type in known or resource.address not in states:
            continue
        if states[resource.address] is ResourceState.EXCLUDED:
            continue
        states[resource.address] = ResourceState.UNPRICED
        reasons[resource.address] = f"{UNKNOWN_TYPE}: {resource.type}"
        changed = True
    if not changed:
        return estimate
    return estimate.model_copy(update={"resource_states": states, "resource_reasons": reasons})


def input_hash(
    *,
    stack_id: uuid.UUID,
    scenario: ScenarioSpec,
    adjustments: PricingAdjustments,
    snapshot_ids: Mapping[str, str],
    engine_id: str,
) -> str:
    """Return the SHA-256 of the canonical JSON of everything an evaluation depends on.

    The scenario's name and version are not part of it, so two scenarios with the same
    content on the same stack share one stored evaluation.
    """
    payload = {
        "engine": engine_id,
        "stack": str(stack_id),
        "scenario": scenario.model_dump(mode="json", exclude={"pricing"}),
        "pricing": adjustments.model_dump(mode="json"),
        "snapshots": dict(sorted(snapshot_ids.items())),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
