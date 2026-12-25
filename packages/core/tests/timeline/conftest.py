"""The example stack that scales, and its evaluations."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from support.fixture_snapshot import realistic_snapshot

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.schema import LoadProfileDef

FIXTURES = Path(__file__).parent.parent / "fixtures"
STACK = FIXTURES / "stacks" / "terraform" / "aws_autoscaled"
DEFINITIONS = FIXTURES / "definitions" / "aws_autoscaled.yaml"

type Evaluate = Callable[..., Evaluation]


@pytest.fixture(scope="session")
def scaled_stack() -> ParsedStack:
    return TerraformParser().parse(STACK, ParseOptions())


@pytest.fixture(scope="session")
def scaled_definitions() -> CompiledDefinitions:
    return compile_definitions(DEFINITIONS.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def evaluator(tmp_path_factory: pytest.TempPathFactory) -> Evaluator:
    prices = SnapshotPriceSource.load([realistic_snapshot(tmp_path_factory.mktemp("prices"))])
    return Evaluator(Catalog.load_builtin(), prices, LibraryBenchmarks.load_builtin())


@pytest.fixture(scope="session")
def evaluate(
    evaluator: Evaluator, scaled_stack: ParsedStack, scaled_definitions: CompiledDefinitions
) -> Evaluate:
    """Evaluate the example under a profile, with other definitions when given."""

    def run(profile: LoadProfileDef | None = None, text: str | None = None) -> Evaluation:
        scenario = Scenario(
            name="test",
            load_inputs=LoadInputs(load_profile=profile),
            overrides={"aws_autoscaling_group.api": {"instance_type": "m6i.large"}},
        )
        definitions = compile_definitions(text) if text is not None else scaled_definitions
        return evaluator.evaluate(scaled_stack, scenario, definitions, with_sweep=False)

    return run
