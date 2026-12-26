"""What the code asks for and nobody could read or place is named, and never reads as covered."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

import pytest
from click.testing import Result
from support.fixture_snapshot import photo_shop_snapshots
from typer.testing import CliRunner

from stackweight.cli.app import app

SERVER = """\
provider "aws" { region = "ap-south-1" }
resource "aws_instance" "api" {
  ami           = "ami-1"
  instance_type = "m6i.large"
}
"""
TERRAFORM = {
    "main.tf": SERVER
    + """\
module "network" { source = "../../network" }
module "logs" {
  source = "example/logs/aws"
  count  = 2
}
resource "digitalocean_droplet" "worker" {
  count = 3
  size  = "s-1vcpu-1gb"
}
resource "random_id" "name" { byte_length = 4 }
resource "null_resource" "wait" {}
data "http" "address" { url = "https://example.com" }
""",
}
CLOUDFORMATION = {
    "template.yaml": """\
AWSTemplateFormatVersion: "2010-09-09"
Resources:
  Api:
    Type: AWS::EC2::Instance
    Properties: {InstanceType: m6i.large, ImageId: ami-1}
  Shared:
    Type: AWS::CloudFormation::Stack
    Properties: {TemplateURL: ./shared.yaml}
  Search:
    Type: Vendor::Search::Cluster
""",
}
ARM = {
    "azuredeploy.json": json.dumps(
        {
            "$schema": "https://schema.management.azure.com/schemas/2019-04-01/"
            "deploymentTemplate.json#",
            "contentVersion": "1.0.0.0",
            "resources": [
                {
                    "type": "Microsoft.Storage/storageAccounts",
                    "apiVersion": "2023-05-01",
                    "name": "photos",
                    "location": "centralindia",
                    "sku": {"name": "Standard_LRS"},
                    "kind": "StorageV2",
                },
                {"type": "Microsoft.New/things", "apiVersion": "2023-05-01", "name": "a"},
                {
                    "type": "Microsoft.Resources/deployments",
                    "apiVersion": "2021-04-01",
                    "name": "shared",
                    "properties": {
                        "mode": "Incremental",
                        "templateLink": {"relativePath": "nested/shared.json"},
                    },
                },
            ],
        }
    )
}
ANSIBLE = {
    "site.yml": """\
- hosts: localhost
  roles: [vendor.search]
  tasks:
    - name: api
      amazon.aws.ec2_instance:
        {name: api, instance_type: m6i.large, region: ap-south-1, image_id: ami-1}
    - name: worker
      community.digitalocean.digital_ocean_droplet: {name: "{{ item }}", size: s-1vcpu-1gb}
      loop: [a, b]
    - name: key
      amazon.aws.ec2_key: {name: api}
    - import_tasks: shared.yml
""",
}
KUSTOMIZE = {
    "kustomization.yaml": "resources: [app.yaml, 'https://github.com/example/base']\n",
    "app.yaml": "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: app}\n",
}
CASES = [
    pytest.param(
        TERRAFORM,
        {"module network": 1, "module logs": 2, "digitalocean_droplet": 3},
        id="terraform",
    ),
    pytest.param(
        CLOUDFORMATION,
        {"nested stack Shared": 1, "Vendor::Search::Cluster": 1},
        id="cloudformation",
    ),
    pytest.param(
        ARM, {"linked template nested/shared.json": 1, "Microsoft.New/things": 1}, id="arm"
    ),
    pytest.param(
        ANSIBLE,
        {
            "role vendor.search": 1,
            "community.digitalocean.digital_ocean_droplet": 2,
            "task file shared.yml": 1,
        },
        id="ansible",
    ),
    pytest.param(KUSTOMIZE, {"part of kustomization.yaml": 1}, id="kustomize"),
    pytest.param(
        {"main.tf": SERVER, "broken.tf": 'resource "aws_instance" {\n'},
        {"part of broken.tf": 1},
        id="broken file",
    ),
]


@pytest.fixture(scope="module")
def prices(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    files = photo_shop_snapshots(tmp_path_factory.mktemp("prices"))
    return [text for path in files for text in ("--prices", str(path))]


def folder(at: Path, files: Mapping[str, str]) -> Path:
    for name, text in files.items():
        path = at / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return at


def run(*args: str) -> Result:
    result = CliRunner().invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return result


@pytest.mark.parametrize(("files", "missing"), CASES)
def test_everything_missing_is_named_and_counts_against_coverage(
    files: dict[str, str], missing: dict[str, int], prices: list[str], tmp_path: Path
) -> None:
    stack = str(folder(tmp_path, files))
    result = run("estimate", stack, *prices, "--format", "json")
    coverage = json.loads(result.stdout)["coverage"]
    assert {x["what"]: x["count"] for x in coverage["left_out"]} == missing
    assert coverage["score"] < 1
    for item in coverage["left_out"]:
        assert item["reason"] in result.stderr
    text = run("estimate", stack, *prices)
    assert f"{sum(missing.values())} left out)" in text.stdout
    for what, count in missing.items():
        name = what if count == 1 else f"{what} ({count})"
        assert f"\n  {name}: " in text.stdout
    assert "Coverage: 100%" not in text.stdout


def test_a_parsed_file_says_it_too(prices: list[str], tmp_path: Path) -> None:
    stack, parsed = folder(tmp_path / "code", TERRAFORM), tmp_path / "stack.json"
    run("parse", str(stack), "--out", str(parsed))
    result = run("estimate", str(parsed), *prices)
    assert "module source outside stack: ../../network" in result.stderr
    assert "6 left out)" in result.stdout


def test_what_only_runs_where_terraform_does_is_not_missing(
    prices: list[str], tmp_path: Path
) -> None:
    code = SERVER + 'resource "random_id" "name" {}\nresource "tls_private_key" "key" {}\n'
    result = run("estimate", str(folder(tmp_path, {"main.tf": code})), *prices)
    assert "left out" not in result.output and "warning: main.tf" not in result.output


def test_a_copy_and_the_live_system_each_miss_their_own(prices: list[str], tmp_path: Path) -> None:
    stack = folder(
        tmp_path,
        {
            "live/main.tf": SERVER,
            "staging/main.tf": SERVER + 'module "extra" { source = "../../extra" }\n',
        },
    )
    result = run("estimate", str(stack), *prices, "--copy", "staging", "--format", "json")
    found = json.loads(result.stdout)
    assert found["coverage"]["left_out"] == []
    [copy] = found["copies"].values() if isinstance(found["copies"], dict) else found["copies"]
    assert "module extra" in json.dumps(copy)


def test_compare_names_what_the_new_side_is_missing(prices: list[str], tmp_path: Path) -> None:
    before = folder(tmp_path / "a", {"main.tf": SERVER})
    after = folder(tmp_path / "b", TERRAFORM)
    result = run("compare", str(before), str(after), *prices)
    assert "In the code but not in the total: module network, module logs (2)" in result.stdout
    assert run("compare", str(before), str(after), *prices, "--format", "markdown").stdout.count(
        "digitalocean\\_droplet (3)"
    )


@pytest.mark.parametrize(
    ("used", "said"), [("size", False), ("syze", True)], ids=["in the code", "nowhere"]
)
def test_an_extra_var_that_nothing_reads_is_named(
    used: str, said: bool, prices: list[str], tmp_path: Path
) -> None:
    code = ANSIBLE["site.yml"].replace("m6i.large", '"{{ size }}"')
    stack = folder(tmp_path, {"site.yml": code})
    result = run("estimate", str(stack), *prices, "--extra-var", f"{used}=m6i.large")
    assert ("nothing in the code takes a value for syze" in result.stderr) is said


def test_scan_and_push_name_a_missing_template(
    prices: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = folder(tmp_path / "repo", CLOUDFORMATION)
    monkeypatch.chdir(repo)
    monkeypatch.setenv("STACKWEIGHT_HOME", str(tmp_path / "home"))
    said = "template.yaml:6: the template of nested stack Shared (./shared.yaml) is not in the"
    assert said in run("scan", *prices).stdout
    data = json.loads(run("scan", *prices, "--json").stdout)
    assert "nested stack Shared" in [x["what"] for x in data["after"]["left_out"]]
    assert said in run("push", *prices, "-m", "First").stdout


def test_a_warning_names_its_file_once_and_counts_in_words(
    prices: list[str], tmp_path: Path
) -> None:
    template = CLOUDFORMATION["template.yaml"].replace(
        "Resources:", "Transform: [Vendor::Macro]\nResources:"
    )
    stack = folder(tmp_path, {"template.yaml": template})
    result = run("estimate", str(stack), *prices)
    assert "warning: template.yaml: macro Vendor::Macro is not run" in result.stderr
    assert "template.yaml: template.yaml" not in result.output
    plain = folder(tmp_path / "one", {"main.tf": SERVER + 'module "a" { source = "../../a" }\n'})
    said = run("parse", str(plain), "--out", str(tmp_path / "stack.json")).stdout
    assert said.rstrip().endswith("1 resource, 1 unknown, 1 warning")


def test_an_address_charge_says_what_the_code_leaves_open(
    prices: list[str], tmp_path: Path
) -> None:
    code = SERVER + 'resource "aws_lb" "web" {\n  load_balancer_type = "application"\n}\n'
    stack = str(folder(tmp_path, {"main.tf": code}))
    items = json.loads(run("estimate", stack, *prices, "--format", "json").stdout)["line_items"]
    [reason] = [i["reason"] for i in items if i["rule_id"] == "aws.public_ipv4"]
    assert reason == "unknown_input: the code does not say its subnets"
