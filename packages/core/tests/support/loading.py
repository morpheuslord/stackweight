"""Helpers that run parts of the load engine for tests."""

from __future__ import annotations

from stackweight.benchmarks.source import BenchmarkSource
from stackweight.graph.build import StackGraph
from stackweight.load.capacity import Utilisation, utilisation
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.drivers import LoadInputs, action_rates, resolve_drivers, resolve_peak_factor
from stackweight.load.routing import Router
from stackweight.load.trace import TraceStore
from stackweight.pricing.source import PriceSource


def evaluate_utils(
    defs: CompiledDefinitions,
    graph: StackGraph,
    benchmarks: BenchmarkSource,
    prices: PriceSource,
    inputs: LoadInputs | None = None,
    excluded: frozenset[str] = frozenset(),
) -> list[Utilisation]:
    """Run drivers, routing and utilisation once."""
    inputs = inputs or LoadInputs()
    trace = TraceStore()
    drivers = resolve_drivers(defs, inputs, trace)
    rates = action_rates(defs, drivers, trace)
    peak = resolve_peak_factor(defs, inputs)
    routed = Router().route(defs, rates, graph, excluded, peak, trace)
    return utilisation(routed, graph, benchmarks, prices, trace)
