from pathlib import Path

import pytest

from stackweight.catalog import Catalog
from stackweight.graph.build import StackGraph, build_graph
from stackweight.models.parsed_stack import ParsedStack

FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.fixture(scope="session")
def fixture_catalog() -> Catalog:
    return Catalog.load_dir(FIXTURES / "catalog")


@pytest.fixture(scope="session")
def dating_stack() -> ParsedStack:
    path = FIXTURES / "stacks" / "terraform" / "aws_dating_app" / "expected.parsed.json"
    return ParsedStack.model_validate_json(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def dating_graph(dating_stack: ParsedStack, fixture_catalog: Catalog) -> StackGraph:
    return build_graph(dating_stack, fixture_catalog)
