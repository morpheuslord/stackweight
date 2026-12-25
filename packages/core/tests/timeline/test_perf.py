"""Time budgets for a stack of 1,000 resources."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from support.estimating import MemoryPrices
from support.large import collecting_rarely, large_stack, quickest
from support.synthetic_stack import synthetic_definitions

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.load.drivers import LoadInputs
from stackweight.models.parsed_stack import ParsedStack
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.profiles import parse_profile

pytestmark = pytest.mark.perf


@pytest.fixture(scope="module")
def large() -> ParsedStack:
    """The 500 synthetic resources, and 500 more that only cost money."""
    return large_stack(1000)


@pytest.fixture(scope="module", autouse=True)
def _as_in_a_program() -> Iterator[None]:
    with collecting_rarely():
        yield


@pytest.fixture(scope="module")
def evaluator() -> Evaluator:
    return Evaluator(Catalog.load_builtin(), MemoryPrices(), LibraryBenchmarks.load_builtin())


def test_an_evaluation_of_1000_resources(evaluator: Evaluator, large: ParsedStack) -> None:
    definitions = synthetic_definitions()
    took, found = quickest(
        lambda: evaluator.evaluate(large, Scenario(name="x"), definitions, with_sweep=False), runs=6
    )
    assert len(large.resources) == 1000
    assert found.load is not None
    assert found.load.latency
    assert took < 0.4


def test_a_sweep_of_1000_resources(evaluator: Evaluator, large: ParsedStack) -> None:
    definitions = synthetic_definitions()
    took, _ = quickest(lambda: evaluator.evaluate(large, Scenario(name="x"), definitions), runs=6)
    assert took < 0.8


def test_a_day_of_1000_resources(evaluator: Evaluator, large: ParsedStack) -> None:
    definitions = synthetic_definitions()
    scenario = Scenario(name="x", load_inputs=LoadInputs(load_profile=parse_profile("day:peak=2")))
    took, found = quickest(
        lambda: evaluator.evaluate(large, scenario, definitions, with_sweep=False), runs=6
    )
    assert found.timeline is not None
    assert found.timeline.profile.step_s == 60
    assert took < 0.9
