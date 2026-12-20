"""The evaluator facade: one scenario's load and estimate (design section 11).

:meth:`Evaluator.evaluate` applies the scenario, runs the load engine when definitions are
given, estimates the cost with the usage and data flows the load produced, fills the
division matrix's monthly cost from the line items, and computes the sweep (utilisation and
total cost at each driver scale). Saturation scales are found by the load engine.

:func:`input_hash` identifies an evaluation's inputs, so a server can cache results.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Mapping, Sequence
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from stackweight.benchmarks.source import BenchmarkSource
from stackweight.catalog import Catalog
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate, LineItem
from stackweight.graph.build import StackGraph
from stackweight.load.capacity import Utilisation
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.division import division_costs, usage_from_load
from stackweight.load.engine import LoadEngine, LoadResult
from stackweight.load.sweep import Sweep, run_sweep, sweep_scales
from stackweight.load.trace import TraceStore
from stackweight.models.parsed_stack import ParsedStack
from stackweight.pricing.source import PriceSource
from stackweight.scenario.apply import apply_scenario
from stackweight.scenario.model import Scenario

__all__ = ["Evaluation", "Evaluator", "cost_by_address", "input_hash"]


class Evaluation(BaseModel):
    """The result of evaluating one scenario.

    Attributes:
        estimate: The cost estimate.
        load: The load result; None when no definitions were given.
        sweep: Utilisation and cost across driver scales; None when not asked for or when
            there is no load.
        input_hash: :func:`input_hash` of the inputs.
        duration_ms: Wall time of the evaluation.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    estimate: Estimate
    load: LoadResult | None
    sweep: Sweep | None
    input_hash: str
    duration_ms: int


def input_hash(
    stack: ParsedStack,
    scenario: Scenario,
    definitions_source: str | None,
    snapshot_ids: Mapping[str, str],
) -> str:
    """Return the SHA-256 (hex) of the canonical JSON of every evaluation input."""
    payload = {
        "stack": json.loads(stack.to_canonical_json()),
        "scenario": scenario.model_dump(mode="json"),
        "definitions": definitions_source,
        "snapshots": dict(sorted(snapshot_ids.items())),
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def cost_by_address(items: Sequence[LineItem]) -> dict[str, Decimal]:
    """Return the monthly cost of priced line items per address."""
    out: dict[str, Decimal] = {}
    for item in items:
        if item.monthly_usd is not None:
            out[item.address] = out.get(item.address, Decimal(0)) + item.monthly_usd
    return out


class Evaluator:
    """Evaluates scenarios: load engine, then estimate engine.

    Args:
        catalog: Cost models, usage mappings and graph rules.
        prices: Where prices and instance sizes come from.
        benchmarks: Where capacities come from.
    """

    def __init__(self, catalog: Catalog, prices: PriceSource, benchmarks: BenchmarkSource) -> None:
        """Create the engines; the evaluator holds no other state."""
        self._catalog = catalog
        self._prices = prices
        self._load = LoadEngine(catalog, benchmarks, prices)
        self._estimate = EstimateEngine(catalog, prices)

    def evaluate(
        self,
        stack: ParsedStack,
        scenario: Scenario,
        definitions: CompiledDefinitions | None,
        *,
        with_sweep: bool = True,
        with_saturation: bool = True,
    ) -> Evaluation:
        """Evaluate ``scenario`` on ``stack``.

        Args:
            stack: The parsed stack.
            scenario: The scenario to apply.
            definitions: The compiled load definitions, or None for a cost-only evaluation.
            with_sweep: Whether to compute the sweep.
            with_saturation: Whether to search for saturation scales.

        Returns:
            The evaluation.

        Raises:
            ScenarioError: When the scenario does not fit the stack.
        """
        started = time.perf_counter()
        graph, excluded = apply_scenario(stack, scenario, self._catalog)
        load: LoadResult | None = None
        if definitions is not None:
            load = self._load.evaluate(
                graph,
                definitions,
                scenario.load_inputs,
                excluded,
                with_saturation=with_saturation,
            )
        estimate = self._estimate.estimate(
            graph,
            load.usage_map() if load is not None else {},
            scenario.pricing,
            load.routing.flows if load is not None else (),
            excluded,
        )
        sweep: Sweep | None = None
        if load is not None and definitions is not None:
            costs = cost_by_address(estimate.line_items)
            load = load.model_copy(update={"division": division_costs(load.division, costs)})
            if with_sweep:
                sweep = self._sweep(graph, definitions, scenario, excluded)
        snapshots = estimate.snapshot_ids
        digest = input_hash(stack, scenario, definitions.source if definitions else None, snapshots)
        return Evaluation(
            estimate=estimate,
            load=load,
            sweep=sweep,
            input_hash=digest,
            duration_ms=round((time.perf_counter() - started) * 1000),
        )

    def _sweep(
        self,
        graph: StackGraph,
        definitions: CompiledDefinitions,
        scenario: Scenario,
        excluded: frozenset[str],
    ) -> Sweep:
        inputs = scenario.load_inputs

        def at(scale: float) -> tuple[Decimal | None, Sequence[Utilisation]]:
            scaled = inputs.model_copy(update={"scale": inputs.scale * scale})
            routed, utils = self._load.route(graph, definitions, scaled, excluded, TraceStore())
            usage = usage_from_load(routed, graph, self._catalog)
            estimate = self._estimate.estimate(
                graph,
                {a: dict(k) for a, k in usage.items()},
                scenario.pricing,
                routed.flows,
                excluded,
            )
            return estimate.totals.total_usd, utils

        return run_sweep(at, sweep_scales())
