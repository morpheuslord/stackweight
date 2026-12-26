"""Finding the environments of a stack, in every way people keep them."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from pathlib import Path

import pytest

from stackweight.environments.found import Place
from stackweight.environments.names import canonical, left_of, spread
from stackweight.environments.reading import not_found
from stackweight.environments.terraform import in_blocks
from stackweight.ingest.environments import Environments, find_environments
from stackweight.parsers.base import ParseOptions

VARIABLE = 'variable "size" {\n  type = number\n}\n'
TEMPLATE = """AWSTemplateFormatVersion: "2010-09-09"
Parameters:
  MaxSize:
    Type: Number
Resources:
  Topic:
    Type: AWS::SNS::Topic
"""
ARM = {
    "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#",
    "contentVersion": "1.0.0.0",
    "parameters": {"size": {"type": "int"}},
    "resources": [{"type": "a/b", "apiVersion": "2020-01-01", "name": "x"}],
}
ARM_VALUES = {
    "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
    "contentVersion": "1.0.0.0",
    "parameters": {"size": {"value": 3}},
}
CHART = "apiVersion: v2\nname: shop\nversion: 0.1.0\n"
PLAY = "- hosts: all\n  tasks: []\n"
OVERLAY = "resources:\n  - ../../base\n"
PARAMETERS = json.dumps([{"ParameterKey": "MaxSize", "ParameterValue": "9"}])


def found_in(root: Path, files: Mapping[str, str]) -> Environments:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return find_environments(root)


def listed(found: Environments) -> dict[str, list[str]]:
    """Return the files behind each environment, the roots it is a folder of aside."""
    out: dict[str, list[str]] = {}
    for f in found.found:
        out.setdefault(f.name, []).extend(f.files)
    return out


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        (
            {"main.tf": VARIABLE, "prod.tfvars": "size=1", "staging.tfvars.json": "{}"},
            {"prod": ["prod.tfvars"], "staging": ["staging.tfvars.json"]},
        ),
        (
            {"main.tf": VARIABLE, "env/prod.tfvars": "", "env/common.tfvars": ""},
            {"prod": ["env/common.tfvars", "env/prod.tfvars"]},
        ),
        (
            {"infra/main.tf": VARIABLE, "environments/prod/terraform.tfvars": ""},
            {"prod": ["environments/prod/terraform.tfvars"]},
        ),
        (
            {"main.tf": VARIABLE, "terraform.eu-prod.tfvars": "", "terraform.tfvars": ""},
            {"eu-prod": ["terraform.eu-prod.tfvars"]},
        ),
        (
            {"main.tf": VARIABLE, "x.auto.tfvars": "", "example.tfvars": ""},
            {},
        ),
        (
            {"main.tf": VARIABLE, "common.tfvars": ""},
            {"common": ["common.tfvars"]},
        ),
        (
            {"chart/Chart.yaml": CHART, "chart/values.yaml": "", "chart/values-prod.yaml": ""},
            {"prod": ["chart/values-prod.yaml"]},
        ),
        (
            {"chart/Chart.yaml": CHART, "deploy/production/values.yaml": "a: 1"},
            {"production": ["deploy/production/values.yaml"]},
        ),
        (
            {"chart/Chart.yaml": CHART, "chart/values/dev.yaml": "", "chart/ci/a-values.yaml": ""},
            {"dev": ["chart/values/dev.yaml"]},
        ),
        (
            {
                "base/kustomization.yaml": "resources: []\n",
                "overlays/prod/kustomization.yaml": OVERLAY,
                "overlays/dev/kustomization.yaml": OVERLAY,
            },
            {"dev": ["overlays/dev"], "prod": ["overlays/prod"]},
        ),
        (
            {
                "azuredeploy.json": json.dumps(ARM),
                "azuredeploy.parameters.prod.json": json.dumps(ARM_VALUES),
                "azuredeploy.parameters.json": json.dumps(ARM_VALUES),
            },
            {"prod": ["azuredeploy.parameters.prod.json"]},
        ),
        (
            {
                "main.bicep": "param size int\nresource a 'x/y@2020-01-01' = {\n}\n",
                "params/prod.bicepparam": "using '../main.bicep'\nparam size = 3\n",
                "main.dev.bicepparam": "using './main.bicep'\nparam size = 3\n",
            },
            {"dev": ["main.dev.bicepparam"], "prod": ["params/prod.bicepparam"]},
        ),
        (
            {
                "shop.yaml": TEMPLATE,
                "shop-prod.parameters.json": PARAMETERS,
                "parameters/staging.json": json.dumps({"Parameters": {"MaxSize": "3"}}),
                "config/dev.json": json.dumps({"color": "blue"}),
            },
            {"prod": ["shop-prod.parameters.json"], "staging": ["parameters/staging.json"]},
        ),
        (
            {
                "template.yaml": TEMPLATE,
                "samconfig.toml": "[default.deploy.parameters]\n[prod.deploy.parameters]\n",
            },
            {"default": ["samconfig.toml"], "prod": ["samconfig.toml"]},
        ),
        (
            {
                "site.yml": PLAY,
                "inventories/prod/hosts.yml": "all: {}\n",
                "inventories/prod/group_vars/all.yml": "a: 1\n",
                "inventories/staging.ini": "[web]\na\n",
            },
            {
                "prod": ["inventories/prod/group_vars/all.yml", "inventories/prod/hosts.yml"],
                "staging": ["inventories/staging.ini"],
            },
        ),
        (
            {
                "site.yml": "- hosts: all\n  vars_files: ['vars/{{ env }}.yml']\n",
                "vars/prod.yml": "a: 1\n",
                "vars/dev.yml": "a: 1\n",
            },
            {"dev": ["vars/dev.yml"], "prod": ["vars/prod.yml"]},
        ),
        (
            {
                "site.yml": PLAY,
                "hosts.ini": "[prod]\na\n[staging]\nb\n",
                "group_vars/prod.yml": "a: 1\n",
                "group_vars/web.yml": "a: 1\n",
            },
            {"prod": ["group_vars/prod.yml"]},
        ),
    ],
)
def test_the_files_behind_each_environment(
    tmp_path: Path, files: dict[str, str], expected: dict[str, list[str]]
) -> None:
    assert listed(found_in(tmp_path, files)) == expected


def test_a_workspace_and_a_variable_name_environments(tmp_path: Path) -> None:
    code = """
variable "environment" {
  type    = string
  default = "dev"
}
locals {
  sizes = {
    # one for each
    prod = { min = 2, max = 20 }
    "dev" = { min = 1, max = 1 }
  }
  size = local.sizes[terraform.workspace]
  big  = var.environment == "staging" ? 1 : 2
}
"""
    found = found_in(tmp_path, {"main.tf": code})
    ways = {(f.name, f.way, f.setting, f.current) for f in found.found}
    assert ways == {
        ("prod", "workspace", "", False),
        ("dev", "workspace", "", False),
        ("staging", "setting", "environment", False),
    }
    picked = found.picked(Place("terraform", "."), "production")
    assert picked is not None
    assert picked.workspace == "prod"


def test_a_map_of_regions_is_no_list_of_environments(tmp_path: Path) -> None:
    code = "locals {\n a = { us-east-1 = 1, eu-west-1 = 2 }\n b = local.a[var.env]\n}\n"
    assert found_in(tmp_path, {"main.tf": code}).names() == []


def test_a_parameter_with_allowed_values(tmp_path: Path) -> None:
    template = TEMPLATE.replace(
        "  MaxSize:\n",
        "  EnvType:\n    Type: String\n    Default: dev\n    AllowedValues:\n      - prod\n"
        "      - dev\n  MaxSize:\n",
    )
    found = found_in(tmp_path, {"shop.yaml": template})
    assert [(f.name, f.setting, f.current) for f in found.found] == [
        ("prod", "EnvType", False),
        ("dev", "EnvType", True),
    ]


def test_what_a_wrapper_works_out_is_named_and_not_read(tmp_path: Path) -> None:
    found = found_in(
        tmp_path,
        {
            "live/prod/app/terragrunt.hcl": "inputs = {\n  size = 3\n}\n",
            "helmfile.yaml": "environments:\n  default:\n  staging:\n    values:\n      - a.yaml\n"
            "releases: []\n",
            "main.tf": VARIABLE,
        },
    )
    assert {(f.name, f.way) for f in found.found} == {("prod", "unread"), ("staging", "unread")}
    assert found.names() == []
    assert not found.has("prod")


def test_one_name_reaches_every_framework_however_it_is_spelled(tmp_path: Path) -> None:
    found = found_in(
        tmp_path,
        {
            "infra/main.tf": VARIABLE,
            "infra/prod.tfvars": "size = 3\n",
            "k8s/base/kustomization.yaml": "resources: []\n",
            "k8s/overlays/production/kustomization.yaml": OVERLAY,
            "k8s/overlays/staging/kustomization.yaml": OVERLAY,
            "chart/Chart.yaml": CHART,
            "chart/values-prd.yaml": "a: 1\n",
        },
    )
    assert found.names() == ["prod", "staging"]
    roots = {k: [p.as_posix() for p in v] for k, v in found.roots("prod").items()}
    assert roots == {"terraform": ["infra"], "kubernetes": ["chart", "k8s/overlays/production"]}
    picked = found.picked(Place("kubernetes", "chart"), "prod")
    assert picked is not None
    assert picked.files == (tmp_path.resolve() / "chart/values-prd.yaml",)


def test_regions_beside_environments_stay(tmp_path: Path) -> None:
    found = found_in(
        tmp_path,
        {
            "main.tf": VARIABLE,
            "prod.tfvars": "",
            "k8s/base/kustomization.yaml": "resources: []\n",
            "k8s/overlays/eu/kustomization.yaml": OVERLAY,
            "k8s/overlays/us/kustomization.yaml": OVERLAY,
        },
    )
    assert len(found.roots("prod")["kubernetes"]) == 2


def test_names() -> None:
    assert canonical("Pre_Prod") == "preprod"
    assert left_of("values-eu.west", {"values"}) == "eu-west"
    assert left_of("prod-secrets", ()) is None
    assert spread(["qa", "production", "prod", "blue"]) == ["prod", "qa", "blue"]
    text = 'a = { x = { y = 1 }\n "b-c" = "}", d = [1, { e = 2 }] }'
    assert list(in_blocks(text, 4)) == ["x", "b-c", "d"]


@pytest.mark.no_cover
def test_a_hostile_stack_ends_soon(tmp_path: Path) -> None:
    long = "a" * 200_000
    maps = "\n".join(f"m{n} = {{\n prod = 1\n}}\nx = local.m{n}[var.env]" for n in range(3000))
    files = {
        "tf/main.tf": f'x = "{long}\n{maps}',
        "tf/more.tf": "contains([" * 20_000 + "{" * 100_000,
        "play/site.yml": f"- hosts: all\n  x: {long}\n",
        "bicep/main.bicep": "resource a 'x/y@2020' = {}\n@allowed(['prod'])\n" + "@" * 100_000,
        "cfn/a.yaml": TEMPLATE + "  A:\n" * 20_000,
        "cfn/samconfig.toml": "[" * 50_000,
        "helmfile.yaml": "environments:\n" + "  a:\n" * 20_000,
    }
    files |= {f"cfn/{n}-params.json": PARAMETERS for n in range(300)}
    files |= {f"play/inventories/e{n}/hosts": "a" for n in range(300)}
    started = time.process_time()
    found_in(tmp_path, files)
    assert time.process_time() - started < 20


def test_a_wrapper_says_why_it_is_not_read(tmp_path: Path) -> None:
    write = {"live/prod/terragrunt.hcl": "inputs = {}\n", "main.tf": VARIABLE}
    found = found_in(tmp_path, write)
    said = not_found(found, ParseOptions(environment="prod"))
    assert said[0].message.startswith(
        "prod is in live/prod/terragrunt.hcl, which is not read. Terragrunt works out"
    )
