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


def test_progress_reports_every_stage_in_order(evaluator: Evaluator) -> None:
    from stackweight.progress import Progress

    seen: list[Progress] = []
    e = evaluator.evaluate(small_stack(), BASE, uploads(), progress=seen.append)
    stages = list(dict.fromkeys(p.stage for p in seen))
    assert stages == ["scenario", "load", "saturation", "pricing", "sweep"]
    fractions = [p.fraction for p in seen]
    assert fractions == sorted(fractions)
    assert fractions[0] == 0.0 and fractions[-1] == 1.0
    sweep = [p for p in seen if p.stage == "sweep"]
    assert [p.done for p in sweep] == list(range(21))
    assert {p.total for p in sweep} == {20}
    assert e.sweep is not None


def test_progress_does_not_change_the_result(evaluator: Evaluator) -> None:
    quiet = evaluator.evaluate(small_stack(), BASE, uploads())
    reported = evaluator.evaluate(small_stack(), BASE, uploads(), progress=lambda _p: None)
    assert evaluation_json(quiet) == evaluation_json(reported)


def test_progress_without_load_or_sweep(evaluator: Evaluator) -> None:
    from stackweight.progress import Progress

    seen: list[Progress] = []
    evaluator.evaluate(small_stack(), BASE, None, with_sweep=True, progress=seen.append)
    assert list(dict.fromkeys(p.stage for p in seen)) == ["scenario", "pricing"]
    assert seen[-1].fraction == 1.0


def test_sweep_without_any_price_has_no_total() -> None:
    from support.estimating import MemoryPrices

    unpriced = Evaluator(scenario_catalog(), MemoryPrices(), LibraryBenchmarks([]))
    e = unpriced.evaluate(small_stack(), BASE, uploads(), with_saturation=False)
    assert e.sweep is not None
    assert all(p.total_usd is None for p in e.sweep.points)  # unknown, never $0
    assert all(p.unpriced > 0 for p in e.sweep.points)


def test_sweep_points_count_unpriced_resources(evaluator: Evaluator) -> None:
    e = evaluator.evaluate(small_stack(), BASE, uploads(), with_saturation=False)
    assert e.sweep is not None
    unpriced = e.estimate.coverage.counts.get(ResourceState.UNPRICED, 0)
    assert {p.unpriced for p in e.sweep.points} == {unpriced}
    assert all(p.total_usd is not None for p in e.sweep.points)


def test_partial_sweep_comes_first_with_coarse_points(evaluator: Evaluator) -> None:
    from stackweight.load.sweep import COARSE_POINTS, Sweep

    partials: list[Sweep] = []
    e = evaluator.evaluate(small_stack(), BASE, uploads(), on_partial_sweep=partials.append)
    assert e.sweep is not None and len(partials) == 1
    coarse = partials[0].points
    assert len(coarse) == COARSE_POINTS
    assert coarse[0] == e.sweep.points[0] and coarse[-1] == e.sweep.points[-1]
    assert all(p in e.sweep.points for p in coarse)
