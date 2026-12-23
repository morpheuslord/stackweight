"""Load engine facade tests. Regenerate the golden with ``pytest --update-golden``."""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from support.estimating import MemoryPrices

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.graph.build import StackGraph
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.drivers import LoadInputs
from stackweight.load.engine import LoadEngine, LoadResult
from stackweight.load.operations import Dimension
from stackweight.load.sweep import peaks_of, run_sweep, sweep_scales

GOLDEN = Path(__file__).parent.parent / "fixtures" / "definitions" / "dating_app.expected.load.json"


@pytest.fixture(scope="module")
def engine(fixture_benchmarks: LibraryBenchmarks, spec_prices: MemoryPrices) -> LoadEngine:
    return LoadEngine(Catalog.load_builtin(), fixture_benchmarks, spec_prices)


@pytest.fixture(scope="module")
def result(
    engine: LoadEngine, stack_graph: StackGraph, dating_defs: CompiledDefinitions
) -> LoadResult:
    return engine.evaluate(stack_graph, dating_defs, LoadInputs(), frozenset())


def test_engine_end_to_end_dating_app(result: LoadResult, request: pytest.FixtureRequest) -> None:
    data = json.loads(result.model_dump_json())
    if request.config.getoption("--update-golden"):
        GOLDEN.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    assert data == json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert LoadResult.model_validate_json(result.model_dump_json()) == result


def test_engine_ranks_bottlenecks_with_saturation(result: LoadResult) -> None:
    top = result.bottlenecks[0]
    assert (top.address, top.dimension) == ("aws_db_instance.main", Dimension.DB_WRITE_PER_S)
    assert top.saturation_method == "linear"
    assert top.saturation_scale == pytest.approx(450 / 7500)
    assert [b.rank for b in result.bottlenecks] == list(range(1, len(result.bottlenecks) + 1))


def test_engine_without_saturation(
    engine: LoadEngine, stack_graph: StackGraph, dating_defs: CompiledDefinitions
) -> None:
    r = engine.evaluate(stack_graph, dating_defs, LoadInputs(), frozenset(), with_saturation=False)
    assert all(b.saturation_scale is None for b in r.bottlenecks)
    assert r.time_of_day is None


def test_engine_usage_and_trace(result: LoadResult) -> None:
    usage = result.usage_map()
    assert usage["aws_s3_bucket.media"]["put_requests_per_month"] == pytest.approx(500 * 730 * 3600)
    util = next(u for u in result.utilisation if u.trace_id is not None)
    assert util.trace_id in result.trace


def test_engine_reports_unserved_and_warnings(
    engine: LoadEngine, stack_graph: StackGraph, dating_defs: CompiledDefinitions
) -> None:
    r = engine.evaluate(stack_graph, dating_defs, LoadInputs(), frozenset({"aws_s3_bucket.media"}))
    assert any(u.reason == "target_excluded" for u in r.routing.unserved)
    assert ("aws_s3_bucket.media", Dimension.OBJECT_PUT_PER_S) not in r.routing.demand


def test_time_profile_mean_must_be_one() -> None:
    with pytest.raises(ValidationError, match=r"average 1\.0"):
        LoadInputs(time_profile=[2.0] * 24)


def test_time_of_day_peaks_at_profile_max(
    engine: LoadEngine, stack_graph: StackGraph, dating_defs: CompiledDefinitions
) -> None:
    profile = [1.0] * 24
    profile[20] = 2.0
    profile[3] = 0.0
    r = engine.evaluate(
        stack_graph,
        dating_defs,
        LoadInputs(time_profile=profile),
        frozenset(),
        with_saturation=False,
    )
    assert r.time_of_day is not None
    assert [p.hour for p in r.time_of_day] == list(range(24))
    best = max(r.time_of_day, key=lambda p: p.util_peak_max or 0.0)
    assert best.hour == 20
    assert best.top_address == "aws_db_instance.main"
    assert r.time_of_day[3].util_peak_max == 0.0
    db = next(
        u
        for u in r.utilisation
        if u.address == "aws_db_instance.main" and u.dimension == "db_write_per_s"
    )
    assert best.util_peak_max == pytest.approx((db.util_avg or 0) * profile[20])


def test_time_of_day_with_nothing_assessable(
    stack_graph: StackGraph, dating_defs: CompiledDefinitions
) -> None:
    engine = LoadEngine(Catalog.load_builtin(), LibraryBenchmarks([]), MemoryPrices())
    r = engine.evaluate(stack_graph, dating_defs, LoadInputs(time_profile=[1.0] * 24), frozenset())
    assert r.time_of_day is not None
    assert {(p.util_peak_max, p.top_address) for p in r.time_of_day} == {(None, None)}
    assert r.bottlenecks == []


def test_sweep_scales_geometric_20_points() -> None:
    scales = sweep_scales()
    assert len(scales) == 20
    assert scales[0] == pytest.approx(0.1)
    assert scales[-1] == 5.0
    ratios = {round(b / a, 9) for a, b in itertools.pairwise(scales)}
    assert len(ratios) == 1


@pytest.mark.parametrize(("n", "low", "high"), [(1, 0.1, 5), (5, 0, 5), (5, 2, 1)])
def test_sweep_scales_rejects_bad_bounds(n: int, low: float, high: float) -> None:
    with pytest.raises(ValueError, match="at least 2 points"):
        sweep_scales(n, low, high)


def test_run_sweep_collects_points(
    engine: LoadEngine, stack_graph: StackGraph, dating_defs: CompiledDefinitions
) -> None:
    from stackweight.load.trace import TraceStore

    def at(scale: float):
        _, utils = engine.route(
            stack_graph, dating_defs, LoadInputs(scale=scale), frozenset(), TraceStore()
        )
        return None, peaks_of(utils)

    sweep = run_sweep(at, [1.0, 2.0])
    key = "aws_db_instance.main|db_write_per_s"
    one, two = (p.util_peak[key] for p in sweep.points)
    assert two == pytest.approx(2 * one)
    assert sweep.points[0].total_usd is None
