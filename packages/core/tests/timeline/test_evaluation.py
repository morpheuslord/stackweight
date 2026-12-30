"""A load profile through the evaluator: what breaks, what holds and what it costs."""

from __future__ import annotations

import math
from decimal import Decimal

import pytest
from timeline.conftest import DEFINITIONS, Evaluate

from stackweight.load.definitions import CompiledDefinitions
from stackweight.scenario.evaluator import Evaluation, input_hash
from stackweight.scenario.model import Scenario, ScenarioError
from stackweight.timeline.profiles import parse_profile
from stackweight.timeline.result import Timeline
from stackweight.timeline.schema import ColdCacheDef, EventDef, LoadProfileDef, ShapeDef

SPIKE = parse_profile("spike:to=5,rise=2m,hold=40m")


def timeline_of(evaluation: Evaluation) -> Timeline:
    assert evaluation.timeline is not None
    return evaluation.timeline


@pytest.fixture(scope="module")
def spike(evaluate: Evaluate) -> Evaluation:
    return evaluate(SPIKE)


@pytest.fixture(scope="module")
def day(evaluate: Evaluate) -> Evaluation:
    return evaluate()


def test_a_spike_breaks_the_group_before_it_can_scale(spike: Evaluation) -> None:
    timeline = timeline_of(spike)
    assert not timeline.summary.holds
    first = next(f for f in timeline.findings if f.severity == "breaks")
    assert (first.address, first.limit) == ("aws_autoscaling_group.api", "cpu_ms_per_s")
    assert 1800 < first.at_s < 2000
    assert "Scaling reacts" in first.message
    assert timeline.summary.first_problem == first.message
    errors = next(f for f in timeline.findings if f.kind == "errors")
    assert errors.caused_by is not None
    assert timeline.findings[errors.caused_by].address == "aws_autoscaling_group.api"


def test_fixes_are_played_and_priced(spike: Evaluation) -> None:
    timeline = timeline_of(spike)
    fixes = {f.do: f for finding in timeline.findings for f in finding.fixes}
    early = next(f for do, f in fixes.items() if "ready before the rise" in do)
    assert early.holds
    assert not any("let it grow" in do for do in fixes), "it breaks before it is at its maximum"
    # Three more instances at the fixture's 0.10 USD an hour, each with an 8 GB root volume at
    # 0.091 USD per GB.
    assert early.usd_per_month == Decimal("219.00") + Decimal("2.18")
    survival = timeline.survival
    assert survival is not None
    assert survival.holds
    assert {s.do.split(":")[0] for s in survival.steps} == {
        "aws_autoscaling_group.api",
        "aws_instance.worker[0]",
    }
    assert survival.usd_per_month == sum(s.usd_per_month or 0 for s in survival.steps)


def test_a_day_costs_the_month_it_is_part_of(day: Evaluation) -> None:
    timeline = timeline_of(day)
    cost = timeline.cost
    assert cost is not None
    assert cost.usd_per_month is not None
    assert len(cost.usd) == 24
    assert float(cost.total_usd) == pytest.approx(float(cost.usd_per_month) * 24 / 730, rel=1e-4)
    average = cost.average_instances["aws_autoscaling_group.api"]
    assert 2 < average < 3
    # What the third instance adds, over the estimate with two all day: 73 USD and its 8 GB volume.
    assert cost.steady_usd_per_month is not None
    more = cost.usd_per_month - cost.steady_usd_per_month
    assert float(more) == pytest.approx((average - 2) * 73.728, rel=0.01)
    assert timeline.summary.holds
    assert timeline.survival is None


def test_a_steady_profile_costs_what_the_estimate_says(evaluate: Evaluate) -> None:
    evaluation = evaluate(LoadProfileDef(kind="steady"))
    cost = timeline_of(evaluation).cost
    assert cost is not None
    assert cost.usd_per_month == cost.steady_usd_per_month
    assert evaluation.load is not None
    settled = {e.action: e for e in evaluation.load.latency if e.load == "average"}
    for series in timeline_of(evaluation).actions:
        assert series.mean_ms[-1] == pytest.approx(settled[series.action].mean_ms, rel=0.01)


def test_series_are_complete_and_small(spike: Evaluation) -> None:
    timeline = timeline_of(spike)
    count = len(timeline.times_s)
    assert count <= 288
    for action in timeline.actions:
        assert len(action.p95_ms) == len(action.offered_per_s) == count
    for limit in timeline.limits:
        assert len(limit.use) == count
    group = next(p for p in timeline.pools if p.address == "aws_autoscaling_group.api")
    assert group.scales_by == "Auto Scaling group"
    assert max(group.serving) == 6
    # The CPU is 18.0% busy before 30:00 and 90.1% after it, 100% with requests waiting. The first
    # five minutes with an average over 50% have 44% of the higher load in them or more. Half of the
    # time they have 94% of it or more, which asks for 2 * 86 / 50 instances.
    assert group.changes[0][1:3] == (2, 4)
    assert 86 <= group.changes[0][3] <= 100
    assert Timeline.model_validate_json(timeline.model_dump_json()) == timeline


def test_every_figure_used_is_listed(spike: Evaluation) -> None:
    used = {a.id: a for a in timeline_of(spike).assumptions}
    assert {"asg.metric_period_s", "ec2.instance_ready_s", "app.service_cv"} <= used.keys()
    assert used["app.service_cv"].basis == "assumed"
    assert used["asg.metric_period_s"].url is not None


def test_what_is_not_known_is_said(spike: Evaluation) -> None:
    gaps = timeline_of(spike).gaps
    assert ("service.mail", "service_call_per_s") in {(a, limit) for a, limit, _ in gaps}


def test_work_from_a_queue_waits_instead_of_failing(spike: Evaluation) -> None:
    timeline = timeline_of(spike)
    worker = next(p for p in timeline.pools if p.address == "aws_instance.worker[0]")
    assert worker.oldest_s is not None
    assert 60 < max(worker.oldest_s) < 900
    receipts = next(a for a in timeline.actions if a.action == "send_receipt")
    assert not receipts.external
    assert max(receipts.error_rate) == 0


def test_an_event_takes_capacity_away(evaluate: Evaluate) -> None:
    lost = EventDef(target="aws_autoscaling_group.api", at="10m", lasts="10m", capacity=0.2)
    missed = EventDef(target="aws_sqs_queue.nothing", at="1m")
    profile = LoadProfileDef(kind="steady", duration="40m", repeats=False, events=[lost, missed])
    timeline = timeline_of(evaluate(profile))
    assert [e.label for e in timeline.events] == ["aws_autoscaling_group.api"]
    first = timeline.findings[0]
    assert 600 <= first.at_s < 700
    assert any(limit == "event" for _, limit, _ in timeline.gaps)


def test_a_cold_cache_sends_every_read_to_the_database(evaluate: Evaluate) -> None:
    text = DEFINITIONS.read_text(encoding="utf-8").replace(
        "time: 4ms, label: Queries}", "time: 4ms, share: 0.1, on_miss: true, label: Queries}"
    )
    profile = LoadProfileDef(
        kind="steady",
        duration="1h",
        repeats=False,
        cold_cache=ColdCacheDef(at="20m", warms_in="10m"),
    )
    timeline = timeline_of(evaluate(profile, text))
    cpu = next(u for u in timeline.limits if u.address == "aws_db_instance.main")
    before, after = cpu.use[len(cpu.use) // 6], max(cpu.use)
    # From 0.1 x 4 ms and orders' 12 ms to 4 ms for every page.
    assert after / before > 2.5
    assert cpu.use[-1] == pytest.approx(before, rel=0.05)


@pytest.mark.parametrize(
    "clients",
    [
        pytest.param("timeout: 10s, retries: 1", id="callers try again"),
        pytest.param("timeout: 10m, retries: 0", id="older instances still have a queue"),
    ],
)
def test_the_load_can_stop_after_an_overload(evaluate: Evaluate, clients: str) -> None:
    text = DEFINITIONS.read_text(encoding="utf-8")
    assert "timeout: 10s, retries: 1" in text
    points = [(0, 1), (120, 1), (180, 15), (480, 15), (481, 0), (2400, 0)]
    profile = LoadProfileDef(kind="points", duration="40m", repeats=False, points=points)
    timeline = timeline_of(evaluate(profile, text.replace("timeout: 10s, retries: 1", clients)))
    pages = next(a for a in timeline.actions if a.action == "view_page")
    assert max(pages.offered_per_s) > 0
    assert pages.offered_per_s[-1] == 0
    assert all(math.isfinite(ms) for ms in pages.p95_ms)
    cpu = next(u for u in timeline.limits if u.address == "aws_autoscaling_group.api")
    assert max(cpu.use) > 1
    assert cpu.use[-1] == 0


def test_an_action_can_have_its_own_shape(evaluate: Evaluate) -> None:
    night = ShapeDef(kind="points", points=[(0, 0), (3600, 0), (3700, 9), (7200, 9)])
    profile = LoadProfileDef(kind="steady", duration="2h", per_action={"place_order": night})
    timeline = timeline_of(evaluate(profile))
    orders = next(a for a in timeline.actions if a.action == "place_order")
    pages = next(a for a in timeline.actions if a.action == "view_page")
    assert orders.offered_per_s[0] == 0
    assert orders.offered_per_s[-1] == pytest.approx(9 * 2.7778, rel=1e-3)
    assert len(set(pages.offered_per_s)) == 1


def test_requests_per_minute_replace_the_average(evaluate: Evaluate) -> None:
    profile = LoadProfileDef(
        kind="points", points=[(0, 3000), (600, 6000)], unit="requests_per_minute"
    )
    timeline = timeline_of(evaluate(profile))
    outside = [a for a in timeline.actions if a.external]
    assert sum(a.offered_per_s[0] for a in outside) == pytest.approx(50, rel=0.02)
    assert sum(a.offered_per_s[-1] for a in outside) == pytest.approx(100, rel=0.02)


def test_an_unknown_action_in_a_profile_is_an_error(evaluate: Evaluate) -> None:
    profile = LoadProfileDef(kind="steady", per_action={"nothing": ShapeDef()})
    with pytest.raises(ScenarioError, match="no action named 'nothing'"):
        evaluate(profile)


def test_the_same_inputs_give_the_same_result(evaluate: Evaluate, spike: Evaluation) -> None:
    assert evaluate(SPIKE).timeline == spike.timeline


def test_a_scenario_without_a_profile_keeps_its_hash(
    scaled_stack: object, scaled_definitions: CompiledDefinitions
) -> None:
    plain = Scenario(name="a")
    changed = plain.model_copy(
        update={"load_inputs": plain.load_inputs.model_copy(update={"load_profile": SPIKE})}
    )
    source = scaled_definitions.source
    before = input_hash(scaled_stack, plain, source, {})  # type: ignore[arg-type]
    assert before != input_hash(scaled_stack, changed, source, {})  # type: ignore[arg-type]
