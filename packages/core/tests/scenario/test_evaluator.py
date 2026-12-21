from __future__ import annotations

import json
from decimal import Decimal

import pytest
from support.estimating import resource
from support.scenarios import (
    UPLOADS_YAML,
    scenario_catalog,
    scenario_prices,
    small_stack,
    uploads,
)

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.estimate.model import ResourceState
from stackweight.load.drivers import LoadInputs
from stackweight.scenario.evaluator import Evaluation, Evaluator, evaluation_json, input_hash
from stackweight.scenario.model import Scenario

BASE = Scenario(name="baseline", is_baseline=True)
WEB_HOURS = Decimal("0.0416") * 730


@pytest.fixture(scope="module")
def evaluator() -> Evaluator:
    return Evaluator(scenario_catalog(), scenario_prices(), LibraryBenchmarks([]))


def total(evaluator: Evaluator, scenario: Scenario) -> Decimal:
    return evaluator.evaluate(small_stack(), scenario, None).estimate.totals.total_usd


def test_cost_only_evaluation(evaluator: Evaluator) -> None:
    e = evaluator.evaluate(small_stack(), BASE, None)
    assert e.load is None and e.sweep is None
    assert e.estimate.totals.total_usd == WEB_HOURS
    assert e.duration_ms >= 0
    assert len(e.input_hash) == 64


def test_override_changes_instance_type_and_cost(evaluator: Evaluator) -> None:
    s = Scenario(name="s", overrides={"aws_instance.web": {"instance_type": "m9.fictional"}})
    assert total(evaluator, s) == Decimal("0.2") * 730


def test_toggle_off_removes_cost(evaluator: Evaluator) -> None:
    e = evaluator.evaluate(
        small_stack(), Scenario(name="s", toggles={"aws_instance.web": False}), None
    )
    assert e.estimate.resource_states["aws_instance.web"] is ResourceState.EXCLUDED
    assert e.estimate.totals.total_usd == 0


def test_count_and_type_fills_priced(evaluator: Evaluator) -> None:
    s = Scenario(name="s", variable_fills={"api_count": 2, "api_type": "t9.fictional"})
    assert total(evaluator, s) == WEB_HOURS * 3


def test_added_resource_priced(evaluator: Evaluator) -> None:
    new = resource("aws_instance.cache", attrs={"instance_type": "m9.fictional"})
    s = Scenario(name="s", added_resources=[new])
    e = evaluator.evaluate(small_stack(), s, None)
    items = [i for i in e.estimate.line_items if i.address == "added.aws_instance.cache"]
    assert items and items[0].monthly_usd == Decimal("0.2") * 730


def test_load_usage_reaches_the_estimate(evaluator: Evaluator) -> None:
    e = evaluator.evaluate(small_stack(), BASE, uploads())
    assert e.load is not None
    puts = next(i for i in e.estimate.line_items if i.component_id == "puts")
    assert puts.quantity == pytest.approx(Decimal(100))
    division = e.load.division
    assert division.usd_per_month is not None
    col = division.resources.index("aws_s3_bucket.media")
    assert division.usd_per_month[0][col] == puts.monthly_usd


def test_sweep_has_cost_per_point(evaluator: Evaluator) -> None:
    e = evaluator.evaluate(small_stack(), BASE, uploads())
    assert e.sweep is not None
    points = e.sweep.points
    assert len(points) == 20
    assert points[0].total_usd is not None and points[-1].total_usd is not None
    assert points[-1].total_usd > points[0].total_usd


def test_without_sweep(evaluator: Evaluator) -> None:
    e = evaluator.evaluate(small_stack(), BASE, uploads(), with_sweep=False, with_saturation=False)
    assert e.sweep is None
    assert e.load is not None


def test_load_inputs_change_usage(evaluator: Evaluator) -> None:
    s = Scenario(name="s", load_inputs=LoadInputs(driver_values={"users": 300}))
    e = evaluator.evaluate(small_stack(), s, uploads(), with_sweep=False)
    puts = next(i for i in e.estimate.line_items if i.component_id == "puts")
    assert puts.quantity == pytest.approx(Decimal(300))


def test_input_hash_stable_and_sensitive() -> None:
    stack = small_stack()
    snaps = {"aws": "snap-aws"}
    first = input_hash(stack, BASE, UPLOADS_YAML, snaps)
    assert first == input_hash(small_stack(), BASE, UPLOADS_YAML, dict(snaps))
    changed = [
        input_hash(stack, BASE.model_copy(update={"name": "other"}), UPLOADS_YAML, snaps),
        input_hash(
            stack,
            Scenario(name="baseline", is_baseline=True, toggles={"a": False}),
            UPLOADS_YAML,
            snaps,
        ),
        input_hash(stack, BASE, UPLOADS_YAML + " ", snaps),
        input_hash(stack, BASE, None, snaps),
        input_hash(stack, BASE, UPLOADS_YAML, {"aws": "snap-2"}),
        input_hash(stack.model_copy(update={"tool_version": "x"}), BASE, UPLOADS_YAML, snaps),
    ]
    assert first not in changed
    assert len(set(changed)) == len(changed)


def _puts(evaluation: Evaluation) -> Decimal | None:
    return next(i for i in evaluation.estimate.line_items if i.component_id == "puts").quantity


def test_hand_usage_replaces_the_load_figure(evaluator: Evaluator) -> None:
    usage = {"aws_s3_bucket.media": {"put_requests_per_month": 7.0}}
    e = evaluator.evaluate(small_stack(), BASE, uploads(), usage=usage)
    assert _puts(e) == pytest.approx(Decimal(7))
    assert e.sweep is not None
    assert len({p.total_usd for p in e.sweep.points}) == 1  # the hand figure does not scale


def test_hand_usage_without_definitions(evaluator: Evaluator) -> None:
    usage = {"aws_s3_bucket.media": {"put_requests_per_month": 9.0}}
    e = evaluator.evaluate(small_stack(), BASE, None, usage=usage)
    assert _puts(e) == pytest.approx(Decimal(9))


def test_input_hash_covers_hand_usage() -> None:
    stack = small_stack()
    snaps = {"aws": "snap-aws"}
    plain = input_hash(stack, BASE, UPLOADS_YAML, snaps)
    assert input_hash(stack, BASE, UPLOADS_YAML, snaps, {}) == plain
    assert input_hash(stack, BASE, UPLOADS_YAML, snaps, {"a": {"k": 1.0}}) != plain


def test_evaluation_json_is_canonical(evaluator: Evaluator) -> None:
    first = evaluation_json(evaluator.evaluate(small_stack(), BASE, uploads()))
    second = evaluation_json(evaluator.evaluate(small_stack(), BASE, uploads()))
    assert first == second
    assert first.endswith("}\n")
    data = json.loads(first)
    assert "duration_ms" not in data
    assert list(data) == sorted(data)
