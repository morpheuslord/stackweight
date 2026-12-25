from __future__ import annotations

import time
from pathlib import Path

import pytest
from support.scenarios import scenario_prices
from support.synthetic_stack import synthetic_definitions, synthetic_stack

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.load.definitions import CompiledDefinitions
from stackweight.models.parsed_stack import ParsedStack
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario

FIXTURE_BENCHMARKS = Path(__file__).parent.parent / "fixtures" / "benchmarks"


@pytest.fixture(scope="module")
def evaluator() -> Evaluator:
    return Evaluator(
        Catalog.load_builtin(), scenario_prices(), LibraryBenchmarks.load_dir(FIXTURE_BENCHMARKS)
    )


@pytest.fixture(scope="module")
def synthetic_500() -> tuple[ParsedStack, Scenario, CompiledDefinitions]:
    stack = synthetic_stack()
    assert len(stack.resources) == 500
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


@pytest.mark.perf
@pytest.mark.skipif(_coverage_running(), reason="timings are not meaningful under coverage")
def test_500_resource_evaluation_under_300ms(evaluator, synthetic_500) -> None:
    evaluator.evaluate(*synthetic_500, with_sweep=False)  # warm caches
    # Best of three runs, so a busy machine does not fail the budget by itself.
    timings = []
    for _ in range(3):
        t = time.process_time()
        evaluator.evaluate(*synthetic_500, with_sweep=False)
        timings.append(time.process_time() - t)
    assert min(timings) < 0.300


@pytest.mark.perf
@pytest.mark.skipif(_coverage_running(), reason="timings are not meaningful under coverage")
def test_progress_reports_keep_the_budget(evaluator, synthetic_500) -> None:
    from stackweight.progress import Throttle

    seen = []
    report = Throttle(seen.append)
    evaluator.evaluate(*synthetic_500, with_sweep=False, progress=report)  # warm caches
    timings = []
    for _ in range(3):
        t = time.process_time()
        evaluator.evaluate(*synthetic_500, with_sweep=False, progress=report)
        timings.append(time.process_time() - t)
    assert min(timings) < 0.300
    assert seen


@pytest.mark.perf
@pytest.mark.skipif(_coverage_running(), reason="timings are not meaningful under coverage")
def test_500_resource_sweep_under_1200ms(evaluator, synthetic_500) -> None:
    # The whole evaluation with its 20-point sweep. Routing every point and pricing every
    # resource again took about 3 s on the machine the budgets were set on.
    evaluator.evaluate(*synthetic_500, with_sweep=True)  # warm caches
    timings = []
    for _ in range(3):
        t = time.process_time()
        evaluation = evaluator.evaluate(*synthetic_500, with_sweep=True)
        timings.append(time.process_time() - t)
    assert evaluation.sweep is not None and len(evaluation.sweep.points) == 20
    assert min(timings) < 1.200
