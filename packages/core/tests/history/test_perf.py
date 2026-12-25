"""Time budget of a comparison: 500 resources, 10 edits, each priced on its own."""

from __future__ import annotations

import time

import pytest
from support.history import assert_adds_up, changed, without
from support.scenarios import scenario_prices
from support.synthetic_stack import synthetic_definitions, synthetic_stack

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.history.explain import Version, explain
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario

BUDGET_SECONDS = 2.0


@pytest.mark.perf
def test_ten_edits_of_500_resources() -> None:
    evaluator = Evaluator(
        Catalog.load_builtin(), scenario_prices(), LibraryBenchmarks.load_builtin()
    )
    stack, load, scenario = synthetic_stack(), synthetic_definitions(), Scenario(name="b")
    after = stack
    for i in range(5):
        after = changed(after, f"aws_instance.worker{i}[3]", instance_type="m9.fictional")
    after = changed(after, "aws_db_instance.main", instance_class="db.t3.large")
    after = changed(after, "aws_db_instance.db3", instance_class="db.t3.large")
    after = without(after, "aws_instance.api[7]", "aws_lb.lb3", "aws_nat_gateway.nat2")
    assert len(stack.resources) == 500
    sides = Version(stack, load, scenario, evaluator), Version(after, load, scenario, evaluator)
    best = float("inf")
    for _ in range(4):
        started = time.process_time()
        change = explain(*sides)
        best = min(best, time.process_time() - started)
    assert len(change.steps) >= 10
    assert_adds_up(change)
    assert best < BUDGET_SECONDS
