"""A result says which scaling it could not follow, and nothing else takes its place."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from timeline.conftest import DEFINITIONS, STACK

from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.profiles import parse_profile
from stackweight.timeline.result import Timeline

SPIKE = parse_profile("spike:to=5,rise=2m,hold=40m")
OWN = """    customized_metric_specification {
      metric_name = "Smiles"
      namespace   = "Mine"
      statistic   = "Average"
    }
"""


@pytest.fixture(scope="module")
def played(tmp_path_factory: pytest.TempPathFactory, evaluator: Evaluator) -> Timeline:
    """The example, whose group now scales on a metric of its own."""
    folder = tmp_path_factory.mktemp("named") / "stack"
    shutil.copytree(STACK, folder)
    code = folder / "main.tf"
    before = code.read_text(encoding="utf-8")
    start = before.index("    predefined_metric_specification {")
    end = before.index("    }\n", start) + len("    }\n")
    code.write_text(before[:start] + OWN + before[end:], encoding="utf-8")
    scenario = Scenario(
        name="test",
        load_inputs=LoadInputs(load_profile=SPIKE),
        overrides={"aws_autoscaling_group.api": {"instance_type": "m6i.large"}},
    )
    stack = TerraformParser().parse(Path(folder), ParseOptions())
    definitions = compile_definitions(DEFINITIONS.read_text(encoding="utf-8"))
    found = evaluator.evaluate(stack, scenario, definitions, with_sweep=False)
    assert found.timeline is not None
    return found.timeline


def test_the_metric_is_a_gap(played: Timeline) -> None:
    gaps = [g for g in played.gaps if g[1] == "scaling"]
    assert len(gaps) == 1
    assert gaps[0][0] == "aws_autoscaling_group.api"
    assert "aws_autoscaling_policy.api_cpu" in gaps[0][2]
    assert "Smiles" in gaps[0][2]


def test_the_group_keeps_its_size_and_the_finding_says_why(played: Timeline) -> None:
    group = next(p for p in played.pools if p.address == "aws_autoscaling_group.api")
    assert set(group.serving) == {group.serving[0]}
    first = next(f for f in played.findings if f.address == "aws_autoscaling_group.api")
    assert "is not followed here" in first.message
    assert not any("max instances" in fix.do for f in played.findings for fix in f.fixes)
