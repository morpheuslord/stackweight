from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest
from support.estimating import MemoryPrices

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.graph.build import StackGraph, build_graph
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from stackweight.pricing.source import InstanceSpec

FIXTURES = Path(__file__).parent.parent / "fixtures"


@dataclass
class SimpleGraph:
    """Resources by address; enough of a graph for target resolution."""

    resources: dict[str, Resource] = field(default_factory=dict)


@pytest.fixture(scope="session")
def dating_yaml() -> str:
    return (FIXTURES / "definitions" / "dating_app.yaml").read_text()


@pytest.fixture(scope="session")
def dating_defs(dating_yaml: str) -> CompiledDefinitions:
    return compile_definitions(dating_yaml)


@pytest.fixture(scope="session")
def dating_stack() -> ParsedStack:
    path = FIXTURES / "stacks" / "terraform" / "aws_dating_app" / "expected.parsed.json"
    return ParsedStack.model_validate_json(path.read_text())


@pytest.fixture
def graph(dating_stack: ParsedStack) -> SimpleGraph:
    return SimpleGraph({r.address: r for r in dating_stack.resources})


@pytest.fixture(scope="session")
def fixture_catalog() -> Catalog:
    return Catalog.load_dir(FIXTURES / "catalog")


@pytest.fixture(scope="session")
def stack_graph(dating_stack: ParsedStack, fixture_catalog: Catalog) -> StackGraph:
    """The dating-app graph after the fixture catalog's expansion rules (adds the standby)."""
    return build_graph(dating_stack, fixture_catalog)


@pytest.fixture(scope="session")
def fixture_benchmarks() -> LibraryBenchmarks:
    """Made-up capacities from ``fixtures/benchmarks`` (fixture-only, never shipped)."""
    return LibraryBenchmarks.load_dir(FIXTURES / "benchmarks")


@pytest.fixture(scope="session")
def spec_prices() -> MemoryPrices:
    """A price source with one made-up instance size: t3.medium in eu-west-1, 2 vCPU."""
    prices = MemoryPrices()
    prices.specs[("aws", "t3.medium", "eu-west-1")] = InstanceSpec(
        vcpu=2, memory_gib=4, network_gbps=5, ebs_mbps=2085
    )
    return prices
