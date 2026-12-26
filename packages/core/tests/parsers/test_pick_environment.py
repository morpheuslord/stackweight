"""Reading a stack for one environment, in every format, and what the others would change."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from stackweight.environments.reading import NOT_FOUND, UnknownEnvironment, check_found
from stackweight.environments.words import adds_instances, unused_words
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

GROUP = """
provider "aws" { region = "eu-west-1" }
variable "max_size" {}
variable "scale" { default = false }
variable "db_password" { default = "" }
resource "aws_autoscaling_group" "web" {
  min_size = 1
  max_size = var.max_size
}
resource "aws_autoscaling_policy" "cpu" {
  count                  = var.scale ? 1 : 0
  name                   = "cpu"
  autoscaling_group_name = aws_autoscaling_group.web.name
}
resource "aws_db_instance" "main" { password = var.db_password }
"""
PROD = 'max_size = 20\nscale = true\ndb_password = "hunter2-long-secret"\n'
TEMPLATE = """AWSTemplateFormatVersion: "2010-09-09"
Parameters:
  MaxSize:
    Type: Number
    Default: 2
Resources:
  Group:
    Type: AWS::AutoScaling::AutoScalingGroup
    Properties:
      MinSize: "1"
      MaxSize: !Ref MaxSize
"""
BY_NAME = """AWSTemplateFormatVersion: "2010-09-09"
Parameters:
  EnvType:
    Type: String
    Default: dev
    AllowedValues: [dev, prod]
Mappings:
  Sizes:
    dev: {Max: 2}
    prod: {Max: 12}
Resources:
  Group:
    Type: AWS::AutoScaling::AutoScalingGroup
    Properties:
      MinSize: "1"
      MaxSize: !FindInMap [Sizes, !Ref EnvType, Max]
"""
ARM = {
    "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#",
    "contentVersion": "1.0.0.0",
    "parameters": {"workers": {"type": "int", "defaultValue": 1}},
    "resources": [
        {
            "type": "Microsoft.Web/serverfarms",
            "apiVersion": "2022-09-01",
            "name": "plan",
            "location": "westeurope",
            "sku": {"name": "P1v3", "capacity": "[parameters('workers')]"},
        }
    ],
}
ARM_PROD = {
    "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
    "contentVersion": "1.0.0.0",
    "parameters": {"workers": {"value": 9}},
}
BICEP = """param workers int = 1
resource plan 'Microsoft.Web/serverfarms@2022-09-01' = {
  name: 'plan'
  location: 'westeurope'
  sku: { name: 'P1v3', capacity: workers }
}
"""
DEPLOYMENT = """apiVersion: apps/v1
kind: Deployment
metadata: {name: web}
spec:
  replicas: %s
  selector: {matchLabels: {app: web}}
  template:
    metadata: {labels: {app: web}}
    spec: {containers: [{name: web, image: nginx}]}
"""
CHART = {
    "chart/Chart.yaml": "apiVersion: v2\nname: shop\nversion: 0.1.0\n",
    "chart/values.yaml": "replicas: 2\n",
    "chart/values-prod.yaml": "replicas: 15\n",
    "chart/values-staging.yaml": "replicas: 3\n",
    "chart/templates/web.yaml": DEPLOYMENT % "{{ .Values.replicas }}",
}
OVERLAY = """resources: [../../base]
replicas:
  - {name: web, count: %d}
"""
PLAY = """- hosts: localhost
  tasks:
    - community.aws.elasticache:
        name: web
        engine: redis
        node_type: cache.t4g.small
        num_nodes: "{{ size }}"
        region: eu-west-1
"""


def write(root: Path, files: Mapping[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def attribute(stack: ParsedStack, name: str) -> list[object]:
    return [r.attributes[name].value for r in stack.resources if name in r.attributes]


FORMATS = {
    "terraform": ({"main.tf": GROUP, "prod.tfvars": PROD}, "max_size", None, 20),
    "terraform folder": (
        {"main.tf": GROUP, "environments/production/app.tfvars": PROD},
        "max_size",
        None,
        20,
    ),
    "cloudformation": (
        {
            "shop.yaml": TEMPLATE,
            "shop-prod.json": json.dumps([{"ParameterKey": "MaxSize", "ParameterValue": "20"}]),
            "parameters/prod.json": json.dumps({"Parameters": {"MaxSize": "20"}}),
        },
        "max_size",
        2,
        20,
    ),
    "samconfig": (
        {
            "template.yaml": TEMPLATE,
            "samconfig.toml": '[default.deploy.parameters]\nparameter_overrides = "MaxSize=2"\n'
            '[prod.deploy.parameters]\nparameter_overrides = "MaxSize=20"\n',
        },
        "max_size",
        2,
        20,
    ),
    "parameter": ({"shop.yaml": BY_NAME}, "max_size", 2, 12),
    "arm": (
        {
            "plan.json": json.dumps(ARM),
            "plan.parameters.prod.json": json.dumps(ARM_PROD),
        },
        "worker_count",
        1,
        9,
    ),
    "bicep": (
        {"main.bicep": BICEP, "main.prod.bicepparam": "using 'main.bicep'\nparam workers = 9\n"},
        "worker_count",
        1,
        9,
    ),
    "helm": (CHART, "replicas", 2, 15),
    "ansible": (
        {
            "site.yml": PLAY.replace("  tasks:", "  vars_files: ['vars/{{ env }}.yml']\n  tasks:"),
            "vars/prod.yml": "size: 20\n",
            "vars/dev.yml": "size: 2\n",
        },
        "num_cache_nodes",
        None,
        20,
    ),
    "ansible inventory": (
        {
            "site.yml": PLAY,
            "environments/prod/hosts.yml": "all: {hosts: {localhost: {}}}\n",
            "environments/prod/group_vars/all.yml": "size: 20\n",
        },
        "num_cache_nodes",
        None,
        20,
    ),
}


@pytest.mark.parametrize("name", FORMATS)
def test_an_environment_is_read_when_it_is_picked(name: str, tmp_path: Path) -> None:
    files, setting, before, after = FORMATS[name]
    root = write(tmp_path, files)
    plain = parse_stack(root, ParseOptions())
    assert attribute(plain, setting) in ([before], [None], [str(before)])
    picked = parse_stack(root, ParseOptions(environment="prod"))
    assert [int(str(v)) for v in attribute(picked, setting)] == [after]
    assert [d.environment for d in picked.deployments] in (["prod"], ["production"])
    unused = next(e for e in plain.environments if e.name in ("prod", "production"))
    assert unused.status == "unused"
    assert [c.value for c in unused.sets if c.attribute == setting] == [str(after)]
    assert next(e for e in picked.environments if e.name == unused.name).status == "picked"
    assert not any(e.sets for e in picked.environments)


def test_picking_is_the_same_as_naming_the_file(tmp_path: Path) -> None:
    root = write(tmp_path, {"main.tf": GROUP, "prod.tfvars": PROD})
    named = parse_stack(root, ParseOptions(var_files=[Path("prod.tfvars")]))
    picked = parse_stack(root, ParseOptions(environment="prod"))
    assert named.resources == picked.resources
    assert [e.status for e in named.environments] == ["default"]


def test_what_is_named_by_hand_wins(tmp_path: Path) -> None:
    root = write(tmp_path, {"main.tf": GROUP, "prod.tfvars": PROD, "mine.tfvars": "max_size = 7\n"})
    options = ParseOptions(environment="prod", var_files=[Path("mine.tfvars")])
    assert attribute(parse_stack(root, options), "max_size") == [7]
    options = options.model_copy(update={"var_overrides": {"max_size": "5"}})
    assert attribute(parse_stack(root, options), "max_size") == ["5"]


def test_one_name_for_every_framework_and_only_its_overlays(tmp_path: Path) -> None:
    root = write(
        tmp_path,
        {
            "infra/main.tf": GROUP,
            "infra/prod.tfvars": PROD,
            "infra/staging.tfvars": "max_size = 3\n",
            "k8s/base/kustomization.yaml": "resources: [web.yaml]\n",
            "k8s/base/web.yaml": DEPLOYMENT % 1,
            "k8s/overlays/production/kustomization.yaml": OVERLAY % 8,
            "k8s/overlays/staging/kustomization.yaml": OVERLAY % 2,
        },
    )
    both = parse_stack(root, ParseOptions())
    assert len(attribute(both, "replicas")) == 2
    prod = parse_stack(root, ParseOptions(environment="prod"))
    assert attribute(prod, "replicas") == [8]
    assert attribute(prod, "max_size") == [20]
    staging = parse_stack(root, ParseOptions(environment="staging"))
    assert [r.address for r in staging.resources if r.provider == "kubernetes"] == [
        r.address for r in prod.resources if r.provider == "kubernetes"
    ]


def test_each_root_can_have_its_own(tmp_path: Path) -> None:
    root = write(
        tmp_path,
        {
            "a/main.tf": GROUP,
            "a/prod.tfvars": "max_size = 20\n",
            "b/main.tf": GROUP,
            "b/prod.tfvars": "max_size = 30\n",
            "b/staging.tfvars": "max_size = 3\n",
        },
    )
    options = ParseOptions(environment="prod", environments={"b": "staging"})
    stack = parse_stack(root, options)
    assert attribute(stack, "max_size") == [20, 3]
    assert {d.root: d.environment for d in stack.deployments} == {"a": "prod", "b": "staging"}


def test_the_effects_belong_to_the_deployment_they_are_of(tmp_path: Path) -> None:
    root = write(
        tmp_path,
        {
            "a/main.tf": GROUP,
            "a/prod.tfvars": "max_size = 20\n",
            "b/main.tf": GROUP,
            "b/prod.tfvars": "max_size = 30\n",
        },
    )
    stack = parse_stack(root, ParseOptions())
    names = {d.name: d.root for d in stack.deployments}
    found = {names[str(e.deployment)]: [c.value for c in e.sets] for e in stack.environments}
    assert found == {"a": ["20"], "b": ["30"]}


def test_a_name_that_is_not_there_is_refused(tmp_path: Path) -> None:
    root = write(tmp_path, {"main.tf": GROUP, "prod.tfvars": PROD})
    stack = parse_stack(root, ParseOptions(environment="qa"))
    assert [w.code for w in stack.warnings] == [NOT_FOUND]
    with pytest.raises(UnknownEnvironment, match=r"called qa \(there are: prod\)"):
        check_found(stack)


def test_the_notes_say_what_would_scale_and_hold_no_secret(tmp_path: Path) -> None:
    root = write(tmp_path, {"main.tf": GROUP, "prod.tfvars": PROD, "dev.tfvars": "max_size=1\n"})
    stack = parse_stack(root, ParseOptions())
    assert unused_words(stack) == [
        "prod.tfvars and dev.tfvars are not in use. Pick one with --env prod. prod.tfvars sets "
        "max_size of aws_autoscaling_group.web to 20 and adds aws_autoscaling_policy.cpu[0] to "
        "aws_autoscaling_group.web."
    ]
    assert adds_instances(stack.environments, "aws_autoscaling_group.web") == (
        "prod.tfvars, which is not in use, sets max_size of aws_autoscaling_group.web to 20"
    )
    assert adds_instances(stack.environments, "aws_instance.other") is None
    for options in (ParseOptions(), ParseOptions(environment="prod")):
        assert "hunter2" not in parse_stack(root, options).model_dump_json()


def test_what_a_parameter_picks_by_itself_is_said(tmp_path: Path) -> None:
    stack = parse_stack(write(tmp_path, {"shop.yaml": BY_NAME}), ParseOptions())
    assert unused_words(stack) == [
        "EnvType=prod is not in use; it is read for dev. Pick one with --env prod. EnvType=prod "
        "sets max_size of cloudformation.aws_autoscaling_group.Group to 12 (it is 2 now)."
    ]


def test_a_stack_without_environments_is_as_it_was(tmp_path: Path) -> None:
    root = write(tmp_path, {"main.tf": GROUP, "terraform.tfvars": "max_size = 4\n"})
    stack = parse_stack(root, ParseOptions())
    assert "environments" not in stack.model_dump(mode="json")
    assert "environment" not in stack.model_dump(mode="json")["deployments"][0]


def test_a_cdk_stage(tmp_path: Path) -> None:
    fixture = Path(__file__).parents[1] / "fixtures" / "stacks" / "cdk" / "staged_app"
    whole = parse_stack(fixture, ParseOptions())
    prod = parse_stack(fixture, ParseOptions(environment="prod"))
    beta = parse_stack(fixture, ParseOptions(environment="beta"))
    assert 0 < len(prod.resources) < len(whole.resources)
    assert not {r.address for r in prod.resources} & {r.address for r in beta.resources}


def test_a_value_file_with_a_mistake_is_named(tmp_path: Path) -> None:
    root = write(tmp_path, {"main.tf": GROUP, "prod.tfvars": "max_size = = 3\n"})
    stack = parse_stack(root, ParseOptions(environment="prod"))
    told = next(w for w in stack.warnings if w.code == "var_file_unreadable")
    assert told.origin is not None
    assert told.origin.file == "prod.tfvars"
