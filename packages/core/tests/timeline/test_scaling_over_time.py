"""Scaling played through the evaluator: instances, response times and cost of a day."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from itertools import pairwise
from typing import Any

import pytest
import yaml
from pydantic import ValidationError
from support.estimating import resource
from support.modelled import model_from
from timeline.conftest import DEFINITIONS, Evaluate

from stackweight.timeline.calendar import MONDAY
from stackweight.timeline.profiles import Curve, parse_profile
from stackweight.timeline.result import PoolSeries, Timeline
from stackweight.timeline.rules import hpa_defaults
from stackweight.timeline.scaling import Idle, Scaling
from stackweight.timeline.schema import LoadProfileDef, ScalingDef
from stackweight.timeline.simulate import Run, simulate
from stackweight.timeline.unfollowed import note_unfollowed

GROUP = "aws_autoscaling_group.api"
WORKER = "aws_instance.worker"
HOUR = 3600.0
INSTANCE = Decimal("0.10") + Decimal("0.091") * 8 / 730
"""What an instance of the group costs an hour in the test's prices, with its root volume."""


def played(
    evaluate: Evaluate, scaling: dict[str, Any], profile: dict[str, Any] | None = None,
    target: str = GROUP, **runtime: object,
) -> Timeline:  # fmt: skip
    """Play the example with ``scaling`` for one group."""
    given = yaml.safe_load(DEFINITIONS.read_text(encoding="utf-8"))
    entry = next(r for r in given["runtime"] if r["target"].startswith(target))
    entry |= {"scaling": scaling, **runtime}
    given["load_profile"] = profile or {"kind": "steady", "duration": "24h", "step": "1m"}
    found = evaluate(None, yaml.safe_dump(given)).timeline
    assert found is not None
    return found


def group(timeline: Timeline, address: str = GROUP) -> PoolSeries:
    return next(p for p in timeline.pools if p.address.startswith(address))


def at(timeline: Timeline, values: list[float], hour: float) -> float:
    """Return the figure of a moment, a little after the full hour so instances have started."""
    return values[max(n for n, t in enumerate(timeline.times_s) if t <= hour * HOUR)]


@pytest.mark.follows("aws_autoscaling_group: instances")
def test_a_schedule_changes_the_count_and_the_cost_of_its_hours(evaluate: Evaluate) -> None:
    timeline = played(
        evaluate,
        {
            "min": 2, "max": 10,
            "schedule": [
                {"cron": "0 8 * * *", "min": 5, "max": 10},
                {"cron": "0 18 * * *", "min": 2, "max": 10},
            ],
        },
    )  # fmt: skip
    serving = group(timeline).serving
    assert [at(timeline, serving, h) for h in (7.5, 8.5, 17.5, 19)] == [2, 5, 5, 2]
    cost = timeline.cost
    assert cost is not None
    extra = Decimal(cost.usd[12]) - Decimal(cost.usd[3])
    assert float(extra) == pytest.approx(float(3 * INSTANCE), rel=2e-3)
    # The average: five for ten hours, two for the rest and the minutes until the alarm takes back.
    assert 3.25 <= cost.average_instances[GROUP] <= 3.4


@pytest.mark.follows("aws_lb: capacity of the balancer")
def test_a_balancer_needs_time_for_a_large_load_that_multiplies(evaluate: Evaluate) -> None:
    for to, warned in (("8", False), ("25", True)):
        timeline = evaluate(parse_profile(f"ramp:to={to},rise=1m,at=30m")).timeline
        assert timeline is not None
        found = [f for f in timeline.findings if f.kind == "sharp_rise"]
        assert bool(found) == warned
        assert all(f.address == "aws_lb.web" for f in found)


def test_a_schedule_goes_by_its_time_zone_and_the_profiles_start(evaluate: Evaluate) -> None:
    schedule = [{"cron": "0 8 * * sat", "timezone": "Asia/Kolkata", "min": 6, "lasts": "2h"}]
    profile = {"kind": "steady", "duration": "24h", "step": "1m", "starts": "saturday"}
    timeline = played(evaluate, {"min": 2, "max": 9, "schedule": schedule}, profile)
    changes = group(timeline).changes
    assert changes[0][0] == 2.5 * HOUR, "08:00 in India is 02:30 UTC"
    assert "profile.timezone" in {a.id for a in timeline.assumptions}
    there = played(evaluate, {"min": 2, "max": 9, "schedule": schedule},
                   profile | {"timezone": "Asia/Kolkata"})  # fmt: skip
    assert group(there).changes[0][0] == 8 * HOUR
    assert "profile.timezone" not in {a.id for a in there.assumptions}


def test_a_day_that_starts_at_noon_is_the_same_day(evaluate: Evaluate) -> None:
    usual = {"kind": "day", "peak": 2, "peak_hour": 20}
    midnight = played(evaluate, {"min": 2}, usual)
    noon = played(evaluate, {"min": 2}, usual | {"starts": "12:00"})
    assert midnight.profile.peak_at_s == pytest.approx(20 * HOUR, abs=120)
    assert noon.profile.peak_at_s == pytest.approx(8 * HOUR, abs=120)
    assert noon.cost is not None
    assert midnight.cost is not None
    assert Decimal(noon.cost.usd_per_month or 0) == pytest.approx(
        Decimal(midnight.cost.usd_per_month or 0), rel=Decimal("0.001")
    )


def test_a_warm_pool_is_quick_and_costs_its_share(evaluate: Evaluate) -> None:
    spike = {"kind": "spike", "to": 4, "rise": "1m", "hold": "40m"}
    slow = played(evaluate, {"min": 2, "max": 12}, spike, ready_after="8m")
    pool = {"size": 4, "ready_after": "30s", "paid": 0.25}
    quick = played(evaluate, {"min": 2, "max": 12, "warm_pool": pool}, spike, ready_after="8m")
    assert quick.summary.failed < 0.7 * slow.summary.failed
    assert group(quick).paid[0] == pytest.approx(2 + 4 * 0.25)
    assert quick.cost is not None
    assert slow.cost is not None
    before = Decimal(quick.cost.usd[0]) - Decimal(slow.cost.usd[0])
    assert before > 0


def test_paid_instances_of_every_hour_make_the_cost(evaluate: Evaluate) -> None:
    timeline = played(evaluate, {"min": 2, "max": 8}, {"kind": "day", "peak": 3, "step": "5m"})
    cost, pool = timeline.cost, group(timeline)
    assert cost is not None
    assert len(pool.paid) == 288
    by_hour = [sum(pool.paid[n * 12 : n * 12 + 12]) / 12 for n in range(24)]
    # A step shows the most there were in it; an instance is paid for until the moment it goes.
    changes = sum(abs(after - before) for _, before, after, _ in pool.changes)
    most, average = sum(by_hour) / 24, cost.average_instances[GROUP]
    assert most - changes / 288 <= average <= most
    assert max(by_hour) > min(by_hour)


def test_spot_instances_go_and_come_back(evaluate: Evaluate) -> None:
    profile = {
        "kind": "steady", "duration": "2h", "step": "30s", "repeats": False,
        "events": [{"target": GROUP, "at": "1h", "interrupt": "50%"}],
    }  # fmt: skip
    timeline = played(evaluate, {"min": 6, "max": 12, "spot": 1.0}, profile, ready_after="4m")
    serving = group(timeline).serving
    assert [at(timeline, serving, h) for h in (0.9, 1.02, 1.1)] == [6, 3, 6]
    without = played(evaluate, {"min": 6, "max": 12}, profile)
    assert any(what == "event" and "spot" in why for _, what, why in without.gaps)


@pytest.mark.parametrize("address", [GROUP, WORKER])
def test_nothing_is_done_while_an_event_takes_everything(evaluate: Evaluate, address: str) -> None:
    profile = {
        "kind": "steady", "duration": "2h", "step": "30s", "repeats": False,
        "events": [{"target": address + ("[*]" if address == WORKER else ""), "at": "1h",
                    "lasts": "10m", "capacity": 0}],
    }  # fmt: skip
    timeline = played(evaluate, {"min": 2, "max": 4}, profile)
    name = "view_page" if address == GROUP else "send_receipt"
    action = next(a for a in timeline.actions if a.action == name)
    during = [n for n, t in enumerate(timeline.times_s) if HOUR <= t < HOUR + 600]
    assert max(action.served_per_s[n] for n in during) < 0.05 * action.served_per_s[0]
    if address == GROUP:
        assert min(action.error_rate[n] for n in during) > 0.95
    else:
        waiting = group(timeline, WORKER).waiting or []
        # 60,000 users with four orders a day are 2.8 a second.
        assert max(waiting) == pytest.approx(600 * 60_000 * 4 / 86_400, rel=0.05)


SITE = """
version: 1
drivers: {rate: {kind: count, value: 20}}
actions:
  look: {rate: drivers.rate, request: {at: aws_instance.web, steps: [{do: compute, time: 20ms}]}}
  tidy:
    rate: drivers.rate
    runs_on: aws_instance.worker
    request:
      steps:
        - {do: queue_message, to: aws_sqs_queue.jobs, receive: 1KB, wait: 5ms}
        - {do: compute, time: 20ms}
runtime:
  - {target: aws_instance.web, vcpus: 1, instances: 1}
  - {target: aws_instance.worker, vcpus: 1, instances: 1, concurrency: 4}
clients: {timeout: 60s}
"""


def rested(rule: Scaling, address: str, action: int) -> tuple[Run, int]:
    """Play an hour of load, one without any, and another of load for a group that may rest."""
    parts = [resource("aws_instance.web"), resource("aws_instance.worker"),
             resource("aws_sqs_queue.jobs")]  # fmt: skip
    model, _ = model_from(SITE, parts)
    p = next(p for p, pool in enumerate(model.pools) if address in pool.members)
    model.pools[p].group.scaling = rule
    model.pools[p].group.ready_after = 40.0
    step = 10.0
    curve = Curve(step, [1.0] * 1080, repeats=False)
    own = Curve(step, [1.0] * 360 + [0.0] * 360 + [1.0] * 360, repeats=False)
    return simulate(model, curve, per_action={action: own}), p


def test_workers_that_went_to_zero_leave_their_messages_in_the_queue() -> None:
    idle = Idle(after=300.0, poll=30.0)
    rule = replace(hpa_defaults(1, 10), metric="backlog", target=50.0, delay=0.0, idle=idle)
    run, p = rested(rule, "aws_instance.worker", 1)
    ready, waiting = run.series.ready[p], run.series.waiting[p]
    assert ready[300] >= 1
    assert ready[500] == 0
    assert run.series.paid[p][500] == 0
    woke = next(n for n in range(720, 1080) if ready[n] > 0)
    # A look at most 30 s after the first messages, and 40 s to start.
    assert 4 <= woke - 720 <= 8
    assert max(waiting[720:woke]) == pytest.approx(20 * 10 * (woke - 720), rel=0.25)
    assert waiting[-1] < 20
    assert sum(run.series.served[1][720:]) == pytest.approx(20 * 360, rel=0.01), "none is lost"


@pytest.mark.parametrize("holds", [False, True])
def test_requests_to_a_group_at_zero_fail_or_wait(holds: bool) -> None:
    idle = Idle(after=300.0, poll=15.0, holds=holds)
    rule = replace(hpa_defaults(1, 10), metric="requests", target=30.0, delay=0.0, idle=idle)
    run, p = rested(rule, "aws_instance.web", 0)
    ready = run.series.ready[p]
    errors, mean = run.series.errors[0], run.series.mean[0]
    woke = next(n for n in range(720, 1080) if ready[n] > 0)
    assert ready[700] == 0
    assert errors[300] == errors[-1] == 0
    if holds:
        assert max(errors[720:]) < 0.02
        assert max(mean[720 : woke + 3]) > 5000, "the first ones wait for the start"
    else:
        assert min(errors[720:woke]) > 0.99
    assert max(errors[woke + 6 :]) < 0.01


def test_more_rules_in_a_definition(evaluate: Evaluate) -> None:
    rules = [{"metric": "requests", "target": 5}]
    timeline = played(evaluate, {"min": 2, "max": 40, "rules": rules})
    # 60,000 users with 84 requests a day are 58 a second: twelve instances at five each.
    assert group(timeline).serving[-1] == 12


def test_a_group_that_follows_its_response_time(evaluate: Evaluate) -> None:
    scaling = {"min": 2, "max": 12, "metric": "response_time", "target": 35}
    calm = played(evaluate, scaling)
    busy = played(evaluate, scaling, {"kind": "steady", "duration": "3h", "step": "1m",
                                      "per_action": {"view_page": {"kind": "points", "points": [
                                          [0, 1], ["30m", 3], ["3h", 3]]}}})  # fmt: skip
    assert group(calm).serving[-1] == 2
    assert group(busy).serving[-1] > 2


def test_a_rule_that_can_not_be_followed_is_named(evaluate: Evaluate) -> None:
    timeline = played(evaluate, {"min": 2, "max": 9, "metric": "memory", "target": 70})
    where, _, why = next(g for g in timeline.gaps if g[1] == "scaling")
    assert where == "aws_autoscaling_policy.api_cpu" or where == GROUP
    assert "memory" in why
    assert set(group(timeline).serving) == {2}


@pytest.mark.parametrize(
    "wrong",
    [
        {"schedule": [{"cron": "0 8 * *", "min": 1}]},
        {"schedule": [{"cron": "0 8 * * *"}]},
        {"schedule": [{"cron": "0 8 * * *", "min": 5, "max": 2}]},
        {"schedule": [{"cron": "0 8 * * *", "min": 5, "timezone": "Nowhere"}]},
        {"schedule": [{"cron": "0 8 * * *", "at": "2026-01-01", "min": 5}]},
        {"rules": [{"metric": "cpu"}]},
        {"warm_pool": {"size": 2}},
        {"behavior": {"in": {"choose": "never"}}},
    ],
)
def test_what_makes_no_sense_is_refused(wrong: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ScalingDef.model_validate(wrong)


@pytest.mark.parametrize("starts", ["18:00", 1080])
def test_a_time_in_yaml_may_be_a_number(starts: object) -> None:
    profile = LoadProfileDef.model_validate({"kind": "steady", "starts": starts})
    assert profile.clock.into_week == 18 * HOUR
    assert LoadProfileDef.model_validate(yaml.safe_load("starts: 2026-11-27")).clock.dated


def test_the_count_changes_no_faster_than_allowed(evaluate: Evaluate) -> None:
    behavior = {"out": {"instances": 1, "every": "5m"}, "in": {"choose": "off"}}
    scaling = {"min": 2, "max": 12, "behavior": behavior, "points_out": 1, "cooldown_out": 0}
    ramp = {"kind": "ramp", "to": 5, "rise": "5m", "hold": "1h"}
    changes = group(played(evaluate, scaling, ramp)).changes
    assert len(changes) > 3
    assert all(after - before == 1 for _, before, after, _ in changes)
    assert all(b[0] - a[0] >= 300 for a, b in pairwise(changes))


def test_what_a_function_has_no_place_for_is_named() -> None:
    text = """
version: 1
drivers: {rate: {kind: count, value: 20}}
actions:
  look:
    rate: drivers.rate
    request: {at: aws_lambda_function.f, steps: [{do: compute, time: 20ms}]}
runtime:
  - {target: aws_lambda_function.f, scaling: {max: 50, warm_pool: {size: 2, ready_after: 1s}}}
"""
    model, _ = model_from(text, [resource("aws_lambda_function.f")])
    note_unfollowed(model, MONDAY, 3600.0)
    note_unfollowed(model, MONDAY, 3600.0)
    said = [why for where, what, why in model.gaps if what == "scaling"]
    assert len(said) == 1
    assert said[0].startswith("warm_pool is left out")
