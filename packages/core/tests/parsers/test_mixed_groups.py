"""A mixed Auto Scaling group runs the first type of its overrides, not its template's."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.templates import parse

from stackweight.catalog import Catalog
from stackweight.graph.build import build_graph
from stackweight.models.values import Source

TERRAFORM = """
provider "aws" { region = "ap-south-1" }
resource "aws_launch_template" "t" { instance_type = "m6i.large" }
resource "aws_autoscaling_group" "g" {
  min_size = 2
  max_size = 4
  mixed_instances_policy {
    launch_template {
      launch_template_specification { launch_template_id = aws_launch_template.t.id }
      OVERRIDES
    }
  }
}
"""
TEMPLATE = """
Resources:
  T:
    Type: AWS::EC2::LaunchTemplate
    Properties: {LaunchTemplateData: {InstanceType: m6i.large}}
  G:
    Type: AWS::AutoScaling::AutoScalingGroup
    Properties:
      MinSize: "2"
      MaxSize: "4"
      MixedInstancesPolicy:
        LaunchTemplate:
          LaunchTemplateSpecification: {LaunchTemplateId: !Ref T, Version: "1"}
          Overrides: OVERRIDES
"""


@pytest.mark.parametrize("terraform", [True, False])
@pytest.mark.parametrize(
    ("types", "priced"), [(["c7i.large", "m5.large"], "c7i.large"), ([], "m6i.large")]
)
def test_the_first_override_is_the_type(
    tmp_path: Path, types: list[str], priced: str, terraform: bool
) -> None:
    if terraform:
        blocks = "\n".join(f'override {{\n instance_type = "{t}"\n}}' for t in types)
        files = {"main.tf": TERRAFORM.replace("OVERRIDES", blocks)}
    else:
        listed = ", ".join(f"{{InstanceType: {t}}}" for t in types)
        files = {"template.yaml": TEMPLATE.replace("OVERRIDES", f"[{listed}]")}
    graph = build_graph(parse(tmp_path, files), Catalog.load_builtin())
    (group,) = (r for r in graph.resources.values() if r.type == "aws_autoscaling_group")
    found = group.attributes["instance_type"]
    assert found.value == priced
    assert (found.source is Source.ASSUMED) is bool(types)
