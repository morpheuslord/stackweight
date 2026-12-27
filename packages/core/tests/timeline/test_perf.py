"""Time budgets for stacks whose load is played over time.

The last ones have groups that scale. Their budgets are about three times what the reference machine
takes, for the slower machines that GitHub gives.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from support.estimating import MemoryPrices
from support.large import collecting_rarely, large_stack, quickest
from support.platform_stack import DAY, platform
from support.realism import catalog, official_prices
from support.synthetic_stack import synthetic_definitions

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.profiles import parse_profile

pytestmark = pytest.mark.perf
SPIKE = "{kind: spike, begin: 0.5, to: 5, at: 30m, rise: 1m, hold: 20m, fall: 5m, duration: 2h}"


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


@pytest.fixture(scope="module")
def priced() -> Evaluator:
    """An evaluator with the official prices, so that every fix gets one."""
    return Evaluator(catalog(), official_prices(), LibraryBenchmarks.load_builtin())


@pytest.mark.parametrize(("profile", "budget"), [(DAY, 36.0), (SPIKE, 9.0)], ids=["day", "spike"])
def test_a_platform_of_200_parts_with_its_fixes(
    priced: Evaluator, tmp_path: Path, profile: str, budget: float
) -> None:
    """Twenty groups scale, and some twenty changes are tried on what breaks."""
    definitions = compile_definitions(platform(tmp_path, profile=profile))
    stack = parse_stack(tmp_path, ParseOptions())
    took, found = quickest(
        lambda: priced.evaluate(stack, Scenario(name="x"), definitions, with_sweep=False), runs=1
    )
    assert len(stack.resources) > 200
    assert found.timeline is not None
    assert found.timeline.survival is not None
    assert found.timeline.survival.holds
    assert took < budget


def test_a_small_shop_that_scales(priced: Evaluator) -> None:
    folder = Path(__file__).parent.parent / "fixtures" / "systems" / "scaling_shop"
    definitions = compile_definitions((folder / "load.yaml").read_text(encoding="utf-8"))
    stack = parse_stack(folder, ParseOptions())
    took, found = quickest(
        lambda: priced.evaluate(stack, Scenario(name="x"), definitions, with_sweep=False), runs=3
    )
    assert found.timeline is not None
    assert len(found.timeline.scaling) > 5
    assert took < 6.0
