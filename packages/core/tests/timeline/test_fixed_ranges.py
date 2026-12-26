"""An autoscaler whose fewest and most are the same number sets the count of its group."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from support import scaling_code as code
from support.played import play, pool_of
from support.scenes_machines import ASG, ECS, MIG, VMSS
from support.scenes_pods import WEB

CPU = "Percentage CPU"


def _mig(least: int, most: int) -> str:
    return code.mig("cpu_utilization { target = 0.5 }", least=least, most=most)


def _ecs(least: int, most: int) -> str:
    text = code.fargate(code.ecs_policy("ECSServiceAverageCPUUtilization", 50), most=most)
    return text.replace("min_capacity       = 2", f"min_capacity       = {least}")


def _scale_set(least: int, most: int) -> str:
    text = code.scale_set(((CPU, True, 70.0, 1), (CPU, False, 30.0, 1)))
    text = text.replace("maximum = 10", f"maximum = {most}")
    return text.replace("minimum = 2", f"minimum = {least}")


def _pods(least: int, most: int) -> str:
    return "---".join([code.deployment(), code.service(), code.hpa(least=least, most=most)])


def _definition(at: str, **runtime: Any) -> str:
    request = {"at": at, "steps": [{"do": "compute", "time": "100ms"}]}
    return yaml.safe_dump({
        "version": 1,
        "drivers": {"rate": {"kind": "rate", "value": 1, "every": "second"}},
        "actions": {"go": {"rate": "drivers.rate", "request": request}},
        "runtime": [{"target": at, **runtime}],
        "load_profile": {"kind": "steady"},
    })  # fmt: skip


@pytest.mark.parametrize(
    ("text", "at", "name"),
    [(_mig, MIG, "main.tf"), (_ecs, ECS, "main.tf"), (_scale_set, VMSS, "main.tf"),
     (_pods, WEB, "app.yaml")],
    ids=["mig", "ecs", "scale-set", "hpa"],
)  # fmt: skip
def test_a_range_of_one_number_is_the_count(
    tmp_path: Path, text: Callable[[int, int], str], at: str, name: str
) -> None:
    """The code of each group says one or two, and its autoscaler exactly six."""
    fixed = play(tmp_path / "fixed", {name: text(6, 6)}, _definition(at))
    assert set(pool_of(fixed, at.split(".")[-1]).paid) == {6}
    wide = play(tmp_path / "wide", {name: text(6, 9)}, _definition(at))
    assert pool_of(wide, at.split(".")[-1]).paid[0] == 6


def test_a_definition_can_fix_the_count(tmp_path: Path) -> None:
    for name, scaling, count in (("both", {"min": 5, "max": 5}, 5), ("most", {"max": 1}, 1)):
        played = play(tmp_path / name, {"main.tf": code.group()}, _definition(ASG, scaling=scaling))
        assert set(pool_of(played, "web").paid) == {count}


@pytest.mark.parametrize(
    ("scaling", "fewest"), [({"min": 2, "max": 6}, 2), ({"metric": "cpu", "target": 60}, 1)]
)
def test_a_group_with_a_fewest_never_goes_to_zero(
    tmp_path: Path, scaling: dict[str, Any], fewest: int
) -> None:
    """The code lets KEDA take the last pod away; the CPU could not start the first one again."""
    trigger = "- {type: aws-sqs-queue, metadata: {queueURL: https://sqs/jobs, queueLength: '5'}}"
    files = {
        "main.tf": 'resource "aws_sqs_queue" "jobs" { name = "jobs" }\n',
        "app.yaml": code.deployment() + "---" + code.scaled_object(trigger, least=0),
    }
    text = yaml.safe_load(_definition(WEB, scaling=scaling))
    points = [[0, 1], [1200, 1], [1201, 0], [5400, 0]]
    text["load_profile"] = {"kind": "points", "points": points}
    timeline = play(tmp_path, files, yaml.safe_dump(text))
    assert min(pool_of(timeline, "web").serving) == fewest
