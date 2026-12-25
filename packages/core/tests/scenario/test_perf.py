"""Time budgets, in processor time: about 1.6 times what the reference machine takes.

``docs/reference/performance.md`` has the figures and the machine. A budget that fails on a busy
machine is worth a second run by itself; one that fails twice is a change that made this slower.
"""

from __future__ import annotations

import tracemalloc
from collections.abc import Iterator
from pathlib import Path

import pytest
from support.large import collecting_rarely, large_stack, quickest, write_prices, write_terraform
from support.scenarios import scenario_prices
from support.synthetic_stack import synthetic_definitions, synthetic_stack

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.load.definitions import CompiledDefinitions
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.pricing.source import PriceQuery
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario

FIXTURE_BENCHMARKS = Path(__file__).parent.parent / "fixtures" / "benchmarks"

type Inputs = tuple[ParsedStack, Scenario, CompiledDefinitions]


@pytest.fixture(scope="module", autouse=True)
def _as_in_a_program() -> Iterator[None]:
    with collecting_rarely():
        yield


@pytest.fixture(scope="module")
def evaluator() -> Evaluator:
    return Evaluator(
        Catalog.load_builtin(), scenario_prices(), LibraryBenchmarks.load_dir(FIXTURE_BENCHMARKS)
    )


@pytest.fixture(scope="module")
def synthetic_500() -> Inputs:
    stack = synthetic_stack()
    assert len(stack.resources) == 500
    return stack, Scenario(name="baseline", is_baseline=True), synthetic_definitions()


@pytest.fixture(scope="module")
def synthetic_5000() -> Inputs:
    stack = large_stack(5000)
    assert len({r.address for r in stack.resources}) == 5000
    return stack, Scenario(name="baseline", is_baseline=True), synthetic_definitions()


def test_synthetic_stack_evaluates(evaluator, synthetic_500) -> None:
    e = evaluator.evaluate(*synthetic_500, with_sweep=False)
    assert e.load is not None
    assert not e.load.routing.unserved
    assert e.load.bottlenecks


def _coverage_running() -> bool:
    try:
        import coverage
    except ImportError:  # pragma: no cover - coverage is a dev dependency
        return False
    return coverage.Coverage.current() is not None


timed = pytest.mark.skipif(_coverage_running(), reason="timings are not meaningful under coverage")


@pytest.mark.perf
@timed
def test_500_resources_evaluate_in_220ms(evaluator, synthetic_500) -> None:
    evaluator.evaluate(*synthetic_500, with_sweep=False)  # warm caches
    took, _ = quickest(lambda: evaluator.evaluate(*synthetic_500, with_sweep=False), runs=8)
    assert took < 0.220


@pytest.mark.perf
@timed
def test_progress_reports_keep_the_budget(evaluator, synthetic_500) -> None:
    from stackweight.progress import Throttle

    seen = []
    report = Throttle(seen.append)
    evaluator.evaluate(*synthetic_500, with_sweep=False, progress=report)  # warm caches
    took, _ = quickest(
        lambda: evaluator.evaluate(*synthetic_500, with_sweep=False, progress=report), runs=8
    )
    assert took < 0.220
    assert seen


@pytest.mark.perf
@timed
def test_500_resources_sweep_in_540ms(evaluator, synthetic_500) -> None:
    # The whole evaluation with its 20-point sweep.
    evaluator.evaluate(*synthetic_500, with_sweep=True)  # warm caches
    took, evaluation = quickest(lambda: evaluator.evaluate(*synthetic_500, with_sweep=True), runs=5)
    assert evaluation.sweep is not None and len(evaluation.sweep.points) == 20
    assert took < 0.540


@pytest.mark.perf
@timed
def test_5000_resources_evaluate_in_1800ms(evaluator, synthetic_5000) -> None:
    took, evaluation = quickest(
        lambda: evaluator.evaluate(*synthetic_5000, with_sweep=False), runs=2
    )
    assert len(evaluation.estimate.resource_states) >= 5000
    assert took < 1.8


@pytest.mark.perf
@timed
def test_5000_resources_sweep_in_3600ms(evaluator, synthetic_5000) -> None:
    took, evaluation = quickest(
        lambda: evaluator.evaluate(*synthetic_5000, with_sweep=True), runs=2
    )
    assert evaluation.sweep is not None and len(evaluation.sweep.points) == 20
    assert took < 3.6


@pytest.mark.perf
@timed
def test_1500_terraform_resources_are_read_in_2600ms(tmp_path) -> None:
    written = write_terraform(tmp_path / "stack", 1500)
    took, parsed = quickest(lambda: parse_stack(tmp_path / "stack", ParseOptions()))
    assert len(parsed.resources) == written
    assert took < 2.6


@pytest.mark.perf
@timed
def test_a_price_snapshot_stays_small_and_is_searched_through_an_index(tmp_path) -> None:
    path = tmp_path / "prices.jsonl.gz"
    write_prices(path, 20_000)
    took, _ = quickest(lambda: SnapshotPriceSource.load([path]), runs=2)
    assert took < 0.4
    tracemalloc.start()
    source = SnapshotPriceSource.load([path])
    kept, _ = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert kept / 20_000 < 1_500  # bytes a row; whole rows as models took about 3,000
    query = PriceQuery(
        provider="aws",
        service="AmazonEC2",
        region="eu-west-1",
        unit="Hrs",
        term="on_demand",
        filters={"instanceType": "m5.4xlarge", "operatingSystem": "Linux", "tenancy": "Shared"},
    )
    assert source.find(query)  # builds the index
    took, _ = quickest(lambda: [source.find(query) for _ in range(100)])
    assert took < 0.03
