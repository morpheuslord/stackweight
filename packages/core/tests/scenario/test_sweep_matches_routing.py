"""The fast sweep (one routing per action, priced parts kept between points) gives the same
figures as routing and pricing every point from scratch."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pytest
from support.fixture_snapshot import DATING_APP_STACK, FIXTURES, dating_app_snapshot
from support.scenarios import scenario_prices
from support.synthetic_stack import DEFINITIONS, synthetic_stack

from stackweight.benchmarks.source import BenchmarkSource, LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.cli.stack_inputs import load_stack
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import ResourceState
from stackweight.load.definitions import compile_definitions
from stackweight.load.division import usage_from_load
from stackweight.load.engine import LoadEngine
from stackweight.load.sweep import peaks_of, sweep_scales
from stackweight.load.trace import TraceStore
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.pricing.source import PriceSource
from stackweight.scenario.apply import apply_scenario
from stackweight.scenario.evaluator import Evaluator, merge_usage
from stackweight.scenario.model import Scenario

FIXTURE_BENCHMARKS = FIXTURES / "benchmarks"
DATING_APP_DEFINITIONS = (FIXTURES / "definitions" / "dating_app.yaml").read_text()


def uneven(source: str, rate_driver: str) -> str:
    """Add a nightly job whose rate does not follow the users, and an action whose rate grows
    with the square of the users, so the actions' rates do not change by one factor."""
    return source.replace(
        "relations:",
        f"""  nightly:
    rate: "drivers.{rate_driver} * 3"
    ops: {{db_write: 50, bytes_out: 1MiB}}
  chatter:
    rate: "drivers.users * drivers.users / 10000000"
    ops: {{api_request: 1, push_notification: 2}}
relations:""",
        1,
    )


@dataclass(frozen=True)
class Case:
    stack: ParsedStack
    prices: PriceSource
    benchmarks: BenchmarkSource
    toggled: str


@pytest.fixture(scope="module")
def cases(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Case]:
    snapshot = dating_app_snapshot(Path(tmp_path_factory.mktemp("prices")))
    return {
        "synthetic": Case(
            synthetic_stack(),
            scenario_prices(),
            LibraryBenchmarks.load_dir(FIXTURE_BENCHMARKS),
            "aws_nat_gateway.egress[1]",
        ),
        "dating_app": Case(
            load_stack(DATING_APP_STACK, ParseOptions(), False),
            SnapshotPriceSource.load([snapshot]),
            LibraryBenchmarks.load_builtin(),
            "aws_nat_gateway.a",
        ),
    }


SOURCES = {
    "synthetic": {"even": DEFINITIONS, "uneven": uneven(DEFINITIONS, "requests_per_user")},
    "dating_app": {
        "even": DATING_APP_DEFINITIONS,
        "uneven": uneven(DATING_APP_DEFINITIONS, "messages_per_user"),
    },
}


def _reference(
    catalog: Catalog, case: Case, scenario: Scenario, source: str, scale: float
) -> tuple[Decimal | None, dict[str, float], int]:
    defs = compile_definitions(source)
    graph, excluded = apply_scenario(case.stack, scenario, catalog)
    inputs = scenario.load_inputs.model_copy(update={"scale": scenario.load_inputs.scale * scale})
    routed, utils = LoadEngine(catalog, case.benchmarks, case.prices).route(
        graph, defs, inputs, excluded, TraceStore()
    )
    estimate = EstimateEngine(catalog, case.prices).estimate(
        graph,
        merge_usage(usage_from_load(routed, graph, catalog), None),
        scenario.pricing,
        routed.flows,
        excluded,
    )
    counts = estimate.coverage.counts
    unpriced = counts.get(ResourceState.UNPRICED, 0)
    # A resource with a charge that has no price counts, though its others are in the total.
    unpriced += len(
        {
            item.address
            for item in estimate.line_items
            if not item.priced
            and item.category != "hidden"
            and estimate.resource_states[item.address] is not ResourceState.UNPRICED
        }
    )
    priced = counts.get(ResourceState.PRICED, 0) + counts.get(
        ResourceState.PRICED_WITH_ASSUMPTIONS, 0
    )
    total = estimate.totals.total_usd if priced or not unpriced else None
    return total, peaks_of(utils), unpriced


@pytest.mark.parametrize("stack", ["synthetic", "dating_app"])
@pytest.mark.parametrize("rates", ["even", "uneven"])
@pytest.mark.parametrize("toggle", [False, True], ids=["baseline", "toggled"])
def test_sweep_matches_routing_every_point(
    cases: dict[str, Case], stack: str, rates: str, toggle: bool
) -> None:
    catalog = Catalog.load_builtin()
    case = cases[stack]
    source = SOURCES[stack][rates]
    scenario = (
        Scenario(name="fewer", toggles={case.toggled: False})
        if toggle
        else Scenario(name="baseline", is_baseline=True)
    )
    evaluator = Evaluator(catalog, case.prices, case.benchmarks)
    sweep = evaluator.evaluate(
        case.stack, scenario, compile_definitions(source), with_saturation=False
    ).sweep
    assert sweep is not None
    scales = sweep_scales()
    assert [p.scale for p in sweep.points] == scales
    for point in sweep.points[:: len(scales) // 5]:
        total, peaks, unpriced = _reference(catalog, case, scenario, source, point.scale)
        assert point.unpriced == unpriced
        if total is None:
            assert point.total_usd is None
        else:
            assert point.total_usd is not None
            assert float(point.total_usd) == pytest.approx(float(total), rel=1e-9)
        assert point.util_peak.keys() == peaks.keys()
        for key, value in peaks.items():
            assert point.util_peak[key] == pytest.approx(value, rel=1e-9, abs=1e-15)


def test_the_dating_app_sweep_is_priced(cases: dict[str, Case]) -> None:
    case = cases["dating_app"]
    evaluator = Evaluator(Catalog.load_builtin(), case.prices, case.benchmarks)
    sweep = evaluator.evaluate(
        case.stack, Scenario(name="b"), compile_definitions(DATING_APP_DEFINITIONS)
    ).sweep
    assert sweep is not None
    totals = [p.total_usd for p in sweep.points]
    assert all(t is not None and t > 0 for t in totals)
    assert totals[-1] > totals[0]  # type: ignore[operator]
