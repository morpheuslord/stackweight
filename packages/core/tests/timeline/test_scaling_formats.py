"""The same autoscaling in every format gives the same rules."""

from __future__ import annotations

import math
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

import pytest
from support.estimating import MemoryPrices
from support.scaling_cases import ALL_FORMATS, HELM, links_of, read_scaling

from stackweight.timeline.infra import read_group
from stackweight.timeline.rules import scaling_of
from stackweight.timeline.scaling import Limit, Plan, Scaling, Step, StepIn
from stackweight.timeline.schema import RuntimeDef


def _files(case: str, form: str) -> dict[str, str]:
    return HELM if form == "helm" else {form: ALL_FORMATS[case][1][form]}


def _read(tmp_path: Path, case: str, form: str) -> Scaling:
    return read_scaling(tmp_path / form, _files(case, form), ALL_FORMATS[case][0])


PAIRS: Final = [
    (case, form)
    for case, (_, forms) in ALL_FORMATS.items()
    for form in forms
    if form != "terraform"
]


@pytest.mark.parametrize(("case", "form"), PAIRS, ids=lambda v: v)
def test_every_format_gives_what_terraform_gives(tmp_path: Path, case: str, form: str) -> None:
    first = _read(tmp_path, case, "terraform")
    assert first.acts or first.plans
    assert _read(tmp_path, case, form) == first


def test_target_tracking(tmp_path: Path) -> None:
    found = _read(tmp_path, "aws-target-tracking", "terraform")
    assert (found.min, found.max, found.metric, found.target) == (2, 10, "cpu", 55)
    assert (found.period, found.points_out, found.warm_up) == (60, 3, 90)
    assert found.points_in > 1e6, "scale in is switched off"


def test_steps_out_and_in_come_together(tmp_path: Path) -> None:
    found = _read(tmp_path, "aws-steps", "terraform")
    assert found.steps == (Step(60, add=1), Step(80, add=3))
    assert found.in_steps == (StepIn(25, remove=1),)
    assert (found.points_out, found.points_in, found.cooldown_in) == (2, 10, 180)
    assert found.alone
    assert not found.also


def test_a_simple_policy_waits_the_groups_cooldown(tmp_path: Path) -> None:
    found = _read(tmp_path, "aws-simple", "terraform")
    assert found.steps == (Step(70, percent=50),)
    assert (found.period, found.points_out, found.cooldown_out) == (300, 2, 120)
    assert found.points_in > 1e6, "nothing removes instances"


def test_a_schedule_alone(tmp_path: Path) -> None:
    found = _read(tmp_path, "aws-schedule", "terraform")
    assert found.plans == (Plan(cron="0 8 * * MON-FRI", timezone="Europe/Berlin", min=6, count=8),)
    assert not found.acts


def test_a_service_by_requests_and_the_clock(tmp_path: Path) -> None:
    found = _read(tmp_path, "aws-ecs", "terraform")
    assert (found.metric, found.target, found.period) == ("requests", 20, 60)
    assert (found.cooldown_out, found.cooldown_in) == (30, 300)
    # EventBridge counts Sunday as 1, cron as 0: 2-6 is Monday to Friday in one, 1-5 in the other.
    night = Plan(cron="0 22 * * 1-5", timezone="Asia/Kolkata", min=1, max=4)
    assert found.plans == (night,)


def test_two_signals_of_a_managed_instance_group(tmp_path: Path) -> None:
    found = _read(tmp_path, "google-mig", "terraform")
    assert (found.metric, found.target, found.warm_up) == ("cpu", pytest.approx(55), 90)
    assert [(r.metric, r.target, r.whole_group) for r in found.also] == [("network_in", 1e6, False)]


def test_an_autoscale_setting_with_a_weekend(tmp_path: Path) -> None:
    found = _read(tmp_path, "azure-setting", "terraform")
    assert found.steps == (Step(75, add=2),)
    assert found.in_steps == (StepIn(25, remove=1),)
    assert (found.average_out, found.average_in) == (600, 900)
    assert (found.cooldown_out, found.cooldown_in) == (180, 360)
    weekend = found.plans[0]
    assert (weekend.cron, weekend.timezone) == ("30 6 * * 0,6", "Europe/Berlin")
    assert (weekend.min, weekend.max) == (1, 3)
    assert weekend.rules is not None
    assert not weekend.rules.acts, "the weekend's profile has no rule of its own"
    assert found.cooldown_all
    assert found.unread == ()


def test_a_container_app_counts_requests_of_a_second(tmp_path: Path) -> None:
    found = _read(tmp_path, "azure-container-app", "terraform")
    assert [(r.metric, r.target) for r in found.rules] == [("requests", 40), ("cpu", 70)]
    assert (found.min, found.max) == (1, 9)
    assert found.idle is not None
    assert (found.idle.after, found.idle.poll) == (300, 30)


def test_a_pod_autoscaler_with_behavior(tmp_path: Path) -> None:
    found = _read(tmp_path, "kubernetes-hpa", "terraform")
    assert [(r.metric, r.target) for r in found.rules] == [("cpu", 65), ("requests", 150)]
    assert (found.min, found.max) == (3, 30)
    assert found.out_limits == (Limit(60, count=2), Limit(30, share=0.5))
    assert (found.out_select, found.burst_out) == ("least", None)
    assert (found.window_out, found.window_in) == (30, 600)
    assert found.in_limits == (Limit(60, share=0.1),)


JUNK: Final = (None, "", "x", -1, 0, True, [], {}, [None], [{}], {"a": [1]}, "1e400")


def _broken(value: Any, junk: Any) -> Iterator[Any]:
    """Yield ``value`` with one part after the other replaced."""
    yield junk
    if isinstance(value, dict):
        for key, inner in value.items():
            yield from ({**value, key: other} for other in _broken(inner, junk))
    elif isinstance(value, list):
        for n, inner in enumerate(value):
            yield from ([*value[:n], other, *value[n + 1 :]] for other in _broken(inner, junk))


@pytest.mark.parametrize("case", ALL_FORMATS)
def test_a_broken_setting_never_stops_the_reading(tmp_path: Path, case: str) -> None:
    kind, forms = ALL_FORMATS[case]
    links = links_of(tmp_path, {"terraform": forms["terraform"]})
    address = links.typed(kind)[0]
    for name in links.graph.resources:
        whole = links.attrs(name)
        for key in list(whole):
            before = whole[key]
            for junk in JUNK:
                for broken in _broken(before, junk):
                    whole[key] = broken
                    found = scaling_of(address, links)
                    if found is not None:
                        assert 0 <= found.min <= found.max
                        assert all(math.isfinite(r.period) and r.period > 0 for r in found.rules)
            whole[key] = before


def test_rules_of_a_definition_take_the_place_of_all_steps_in_the_code(tmp_path: Path) -> None:
    links = links_of(tmp_path, {"terraform": ALL_FORMATS["aws-steps"][1]["terraform"]})

    def given(**scaling: Any) -> Scaling:
        entry = RuntimeDef(target="aws_autoscaling_group.web", scaling=scaling)
        found = read_group("aws_autoscaling_group.web", links, MemoryPrices(), [entry]).scaling
        assert found is not None
        return found

    more = given(steps=[{"above": 80, "add": 1}], scale_in={"under": 40, "remove": 3})
    assert (more.steps, more.in_steps) == ((Step(80, add=1),), ())
    assert (more.under, more.remove, more.alone) == (40, 3, True)
    track = given(target=50, rules=[{"metric": "requests", "target": 5}])
    assert not track.in_steps
    assert not any(rule.alone for rule in track.rules), "both have to agree before any goes"
