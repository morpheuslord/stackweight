"""What a played load says about a group's scaling: too low, blind, unsteady, or empty."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from support.estimating import resource
from support.modelled import model_from
from timeline.conftest import Evaluate
from timeline.test_scaling_over_time import GROUP, SITE, played

from stackweight.timeline.findings import find_problems, instances, span
from stackweight.timeline.fixes import try_fixes
from stackweight.timeline.model import LoadModel
from stackweight.timeline.profiles import Curve
from stackweight.timeline.result import Finding, Timeline
from stackweight.timeline.rules import hpa_defaults
from stackweight.timeline.scaling import Idle
from stackweight.timeline.simulate import Run, simulate

RISE = {"kind": "ramp", "to": 4, "rise": "20m", "hold": "2h"}


def told(timeline: Timeline, kind: str) -> Finding | None:
    return next((f for f in timeline.findings if f.kind == kind), None)


def test_a_maximum_that_is_too_low_for_a_rule_on_requests(evaluate: Evaluate) -> None:
    scaling = {"min": 2, "max": 5, "metric": "requests", "target": 20}
    found = told(played(evaluate, scaling, RISE), "at_most_instances")
    assert found is not None
    # 58 requests a second times four at 20 each: twelve.
    assert "maximum of 5 instances" in found.message
    assert "asks for up to 12" in found.message
    enough = played(evaluate, scaling | {"max": 12}, RISE)
    assert told(enough, "at_most_instances") is None


def test_the_maximum_told_is_that_of_the_hour(evaluate: Evaluate) -> None:
    scaling = {
        "min": 2, "max": 12, "metric": "requests", "target": 20,
        "schedule": [{"cron": "0 1 * * *", "max": 4, "min": 2, "lasts": "1h"}],
    }  # fmt: skip
    found = told(played(evaluate, scaling, RISE), "at_most_instances")
    assert found is not None
    assert found.at_s >= 3600 - 60
    assert "maximum of 4 instances" in found.message


def test_a_rule_on_the_cpu_does_not_see_that_every_place_is_taken(evaluate: Evaluate) -> None:
    """Requests that wait on a database hold their places while the CPU is idle."""
    scaling: dict[str, Any] = {"min": 2, "max": 12, "target": 60}
    timeline = played(evaluate, scaling, RISE, concurrency=1)
    found = told(timeline, "unseen_load")
    assert found is not None
    assert found.address == GROUP
    assert "doesn't see it: cpu" in found.message
    seeing = played(evaluate, scaling | {"metric": "places"}, RISE, concurrency=1)
    assert told(seeing, "unseen_load") is None


def test_rules_that_take_back_what_they_added(evaluate: Evaluate) -> None:
    steps = {"steps": [{"above": 40, "add": 4}], "scale_in": {"under": 38, "remove": 4}}
    quick = {"points_out": 1, "points_in": 1, "period": "1m", "delay": 0, "warm_up": 0,
             "cooldown_out": 0, "cooldown_in": 0}  # fmt: skip
    level = {"kind": "steady", "duration": "3h", "step": "1m"}
    profile = level | {"per_action": {"view_page": {"kind": "points", "points": [
        [0, 1], ["30m", 1.8], ["3h", 1.8]]}}}  # fmt: skip
    timeline = played(evaluate, {"min": 2, "max": 12, **steps, **quick}, profile)
    found = told(timeline, "flapping")
    assert found is not None
    assert "between 2 and 6 instances" in found.message
    assert told(played(evaluate, {"min": 2, "max": 12, "target": 50}, profile), "flapping") is None


def _emptied(holds: bool) -> tuple[LoadModel, Run, Curve]:
    model, _ = model_from(SITE, [resource("aws_instance.web"), resource("aws_instance.worker"),
                                 resource("aws_sqs_queue.jobs")])  # fmt: skip
    p = next(p for p, pool in enumerate(model.pools) if "aws_instance.web" in pool.members)
    idle = Idle(after=300.0, poll=15.0, holds=holds)
    rule = replace(hpa_defaults(1, 10), metric="requests", target=30.0, delay=0.0, idle=idle)
    model.pools[p].group.scaling = rule
    model.pools[p].group.ready_after = 40.0
    curve = Curve(10.0, [1.0] * 90 + [0.0] * 180 + [1.0] * 90, repeats=False)
    return model, simulate(model, curve), curve


@pytest.mark.parametrize(("holds", "word"), [(False, "fail"), (True, "wait")])
def test_requests_that_find_nobody(holds: bool, word: str) -> None:
    model, run, curve = _emptied(holds)
    fixes = try_fixes(model, run, lambda changed: simulate(changed, curve))
    found = next(f for f in find_problems(model, run, fixes) if f.kind == "no_instances")
    assert f"that come at 00:45 {word}" in found.message
    assert found.severity == ("slows" if holds else "breaks")
    assert found.fixes[0].holds
    assert "keep one instance" in found.fixes[0].do


def test_a_minimum_that_is_too_low_before_the_rise(evaluate: Evaluate) -> None:
    spike = {"kind": "spike", "to": 6, "rise": "1m", "hold": "40m"}
    timeline = played(evaluate, {"min": 2, "max": 30}, spike)
    first = next(f for f in timeline.findings if f.kind == "overloaded")
    assert "at its minimum of 2 when the load rose" in first.message
    assert "Scaling reacts" in first.message


def test_a_higher_maximum_also_counts_in_the_plans(evaluate: Evaluate) -> None:
    scaling = {
        "min": 2, "max": 4,
        "schedule": [{"cron": "0 0 * * *", "min": 2, "max": 4}],
    }  # fmt: skip
    timeline = played(evaluate, scaling, RISE | {"to": 10}, ready_after="10s")
    fixes = [f for found in timeline.findings for f in found.fixes]
    grown = next(f for f in fixes if f.setting == "max instances")
    assert grown.holds or grown.then is not None
    assert not grown.then or "maximum of 4" not in grown.then


def test_one_instance_is_no_instances() -> None:
    assert [instances(n) for n in (1, 2, 2.5, 1000)] == [
        "1 instance", "2 instances", "2.5 instances", "1,000 instances",
    ]  # fmt: skip


def test_short_times_keep_their_halves() -> None:
    told = [span(s) for s in (0.2, 89, 90, 150, 300, 330, 590, 660, 7200)]
    assert told == [
        "1 s", "89 s", "1.5 min", "2.5 min", "5 min", "5.5 min", "9.8 min", "11 min", "2.0 h",
    ]  # fmt: skip
