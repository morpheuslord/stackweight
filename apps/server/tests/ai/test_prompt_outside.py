"""The AI prompt holds the requests and the access map of an app with outside services."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.platform_prices import catalog, price_source

from stackweight.access import access_map
from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario
from stackweight_server.ai.prompt import Topic, build_prompt
from stackweight_server.services.evaluation import drawn_graph

FIXTURES = Path(__file__).parents[4] / "packages/core/tests/fixtures"


@pytest.fixture(scope="module")
def prompts(tmp_path_factory: pytest.TempPathFactory) -> dict[Topic, str]:
    stack = parse_stack(FIXTURES / "stacks/terraform/outside_app", ParseOptions())
    source = (FIXTURES / "definitions/outside_app.yaml").read_text()
    prices = price_source(tmp_path_factory.mktemp("prices"), [])
    evaluator = Evaluator(catalog(), prices, LibraryBenchmarks.load_builtin())
    result = evaluator.evaluate(
        stack, Scenario(name="baseline", is_baseline=True), compile_definitions(source)
    )
    rules = access_map(drawn_graph(stack, source))[0]
    topics: tuple[Topic, ...] = ("access", "load", "cost")
    return {
        topic: build_prompt(
            topic=topic,
            stack=stack,
            estimate=result.estimate,
            load=result.load,
            unpriced=[],
            inputs=LoadInputs(),
            rules=rules,
            checks=result.access,
        ).prompt
        for topic in topics
    }


def test_access_topic_holds_who_can_reach_what(prompts: dict[Topic, str]) -> None:
    text = prompts["access"]
    assert "- aws_lb.api: reachable by cloudflare" in text
    assert "- worth a look: supabase_project.main accepts connections from any address" in text
    assert "Steps of the load checked against the rules" in text


def test_load_topic_holds_the_requests_step_by_step(prompts: dict[Topic, str]) -> None:
    text = prompts["load"]
    assert "- open_page: 4.63/s, handled by vercel_project.web in 85 ms" in text
    assert "  - call cloudflare_zone.shop: 60 ms" in text
    assert "without the price of" in text


def test_cost_topic_leaves_both_out(prompts: dict[Topic, str]) -> None:
    assert "reachable by" not in prompts["cost"]
    assert "Requests, step by step" not in prompts["cost"]
