"""Time budgets for a stack of 1,000 resources."""

from __future__ import annotations

import time
from collections.abc import Callable

import pytest
from support.estimating import MemoryPrices
from support.synthetic_stack import synthetic_definitions, synthetic_stack

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.load.drivers import LoadInputs
from stackweight.models.parsed_stack import ParsedStack
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.profiles import parse_profile

pytestmark = pytest.mark.perf


@pytest.fixture(scope="module")
def large() -> ParsedStack:
    """The 500 synthetic resources, and 500 more that only cost money."""
    stack = synthetic_stack()
    more = [
        r.model_copy(update={"address": r.address.replace(".", ".second_", 1)})
        for r in stack.resources
    ]
    return stack.model_copy(update={"resources": [*stack.resources, *more]})


@pytest.fixture(scope="module")
def evaluator() -> Evaluator:
    return Evaluator(Catalog.load_builtin(), MemoryPrices(), LibraryBenchmarks.load_builtin())


def quickest(once: Callable[[], Evaluation]) -> tuple[float, Evaluation]:
    best = float("inf")
    for _ in range(3):
        started = time.perf_counter()
        found = once()
        best = min(best, time.perf_counter() - started)
    return best, found


def test_an_evaluation_of_1000_resources(evaluator: Evaluator, large: ParsedStack) -> None:
    definitions = synthetic_definitions()
    took, found = quickest(
        lambda: evaluator.evaluate(large, Scenario(name="x"), definitions, with_sweep=False)
    )
    assert len(large.resources) == 1000
    assert found.load is not None
    assert found.load.latency
    assert took < 1.0


def test_a_sweep_of_1000_resources(evaluator: Evaluator, large: ParsedStack) -> None:
    definitions = synthetic_definitions()
    took, _ = quickest(lambda: evaluator.evaluate(large, Scenario(name="x"), definitions))
    assert took < 2.5


def test_a_day_of_1000_resources(evaluator: Evaluator, large: ParsedStack) -> None:
    definitions = synthetic_definitions()
    scenario = Scenario(name="x", load_inputs=LoadInputs(load_profile=parse_profile("day:peak=2")))
    took, found = quickest(
        lambda: evaluator.evaluate(large, scenario, definitions, with_sweep=False)
    )
    assert found.timeline is not None
    assert found.timeline.profile.step_s == 60
    assert took < 2.0
