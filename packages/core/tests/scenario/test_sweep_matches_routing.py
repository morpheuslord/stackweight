"""The fast sweep (one routing per action, priced parts kept between points) gives the same
figures as routing and pricing every point from scratch."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from support.scenarios import scenario_prices
from support.synthetic_stack import DEFINITIONS, synthetic_stack

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.estimate.engine import EstimateEngine
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.load.division import usage_from_load
from stackweight.load.engine import LoadEngine
from stackweight.load.sweep import peaks_of, sweep_scales
from stackweight.load.trace import TraceStore
from stackweight.models.parsed_stack import ParsedStack
from stackweight.scenario.apply import apply_scenario
from stackweight.scenario.evaluator import Evaluator, merge_usage
from stackweight.scenario.model import Scenario

FIXTURE_BENCHMARKS = Path(__file__).parent.parent / "fixtures" / "benchmarks"

# A nightly job whose rate does not follow the users, and an action whose rate grows with
# the square of the users: the actions' rates do not change by one common factor.
UNEVEN = DEFINITIONS.replace(
    "relations:",
    """  nightly:
    rate: "drivers.requests_per_user * 3"
    ops: {db_write: 50, bytes_out: 1MiB}
  chatter:
    rate: "drivers.users * drivers.users / 10000000"
    ops: {api_request: 1, push_notification: 2}
relations:""",
)


@pytest.fixture(scope="module")
def parts() -> tuple[Catalog, LibraryBenchmarks, Evaluator]:
    catalog = Catalog.load_builtin()
    benchmarks = LibraryBenchmarks.load_dir(FIXTURE_BENCHMARKS)
    return catalog, benchmarks, Evaluator(catalog, scenario_prices(), benchmarks)


def _reference(
    catalog: Catalog,
    benchmarks: LibraryBenchmarks,
    stack: ParsedStack,
    scenario: Scenario,
    defs: CompiledDefinitions,
    scale: float,
) -> tuple[Decimal, dict[str, float]]:
    prices = scenario_prices()
    graph, excluded = apply_scenario(stack, scenario, catalog)
    inputs = scenario.load_inputs.model_copy(update={"scale": scenario.load_inputs.scale * scale})
    routed, utils = LoadEngine(catalog, benchmarks, prices).route(
        graph, defs, inputs, excluded, TraceStore()
    )
    estimate = EstimateEngine(catalog, prices).estimate(
        graph,
        merge_usage(usage_from_load(routed, graph, catalog), None),
        scenario.pricing,
        routed.flows,
        excluded,
    )
    return estimate.totals.total_usd, peaks_of(utils)


@pytest.mark.parametrize("source", [DEFINITIONS, UNEVEN], ids=["even", "uneven"])
@pytest.mark.parametrize(
    "scenario",
    [
        Scenario(name="baseline", is_baseline=True),
        Scenario(name="fewer", toggles={"aws_nat_gateway.egress[1]": False}),
    ],
    ids=["baseline", "toggled"],
)
def test_sweep_matches_routing_every_point(parts, source: str, scenario: Scenario) -> None:
    catalog, benchmarks, evaluator = parts
    stack = synthetic_stack()
    defs = compile_definitions(source)
    sweep = evaluator.evaluate(stack, scenario, defs, with_saturation=False).sweep
    assert sweep is not None
    scales = sweep_scales()
    assert [p.scale for p in sweep.points] == scales
    for point in sweep.points[:: len(scales) // 5]:
        total, peaks = _reference(catalog, benchmarks, stack, scenario, defs, point.scale)
        assert point.total_usd is not None
        assert float(point.total_usd) == pytest.approx(float(total), rel=1e-9)
        assert point.util_peak.keys() == peaks.keys()
        for key, value in peaks.items():
            assert point.util_peak[key] == pytest.approx(value, rel=1e-9, abs=1e-15)
