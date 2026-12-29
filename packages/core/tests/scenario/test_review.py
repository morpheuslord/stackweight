"""Only the values a price or a limit depends on are asked for, once each, and never a secret."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from support.platform_prices import catalog, price_source

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog.loader import Catalog
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario
from stackweight.scenario.review import ReviewedUnknown, review

TERRAFORM = """
provider "aws" { region = "us-east-1" }
variable "client_name" { type = string }
variable "size" { type = string }
variable "most" { type = number }
variable "role_arn" { type = string }
variable "db_password" { type = string }
data "aws_ssm_parameter" "key" { name = "k" }
resource "aws_instance" "api" {
  instance_type = var.size
  tags          = { Client = var.client_name }
}
resource "aws_instance" "worker" { instance_type = var.size }
resource "aws_autoscaling_group" "g" {
  name             = var.client_name
  min_size         = 1
  max_size         = var.most
  desired_capacity = 1
}
resource "aws_lambda_function" "f" {
  function_name = var.client_name
  role          = var.role_arn
  s3_bucket     = data.aws_ssm_parameter.key.value
  environment { variables = { CLIENT = var.client_name } }
}
resource "aws_db_instance" "d" {
  instance_class = "db.t3.micro"
  password       = var.db_password
}
"""
CLOUDFORMATION = """
Parameters:
  RoleArn: {Type: String}
  WazuhApiSecretArn: {Type: String}
  ClientName: {Type: String}
  InstanceType: {Type: String}
Resources:
  Fn:
    Type: AWS::Lambda::Function
    Properties:
      Role: !Ref RoleArn
      FunctionName: !Ref ClientName
      Handler: index.handler
      Runtime: python3.13
      MemorySize: 256
      Code: {ZipFile: "x"}
      Environment: {Variables: {WAZUH: !Ref WazuhApiSecretArn}}
  Server:
    Type: AWS::EC2::Instance
    Properties: {InstanceType: !Ref InstanceType, ImageId: ami-0123456789abcdef0}
"""


def _reviewed(folder: Path, name: str, text: str) -> list[ReviewedUnknown]:
    (folder / name).write_text(text, encoding="utf-8")
    return review(parse_stack(folder, ParseOptions()), Catalog.load_builtin())


@pytest.fixture(scope="module")
def terraform(tmp_path_factory: pytest.TempPathFactory) -> list[ReviewedUnknown]:
    return _reviewed(tmp_path_factory.mktemp("tf"), "main.tf", TERRAFORM)


def test_a_variable_matters_as_much_as_what_reads_it(terraform: list[ReviewedUnknown]) -> None:
    found = {u.variable: u for u in terraform if u.address is None}
    assert (found["size"].read_by, len(found["size"].readers)) == ("price", 2)
    assert found["most"].read_by == "capacity"
    assert found["client_name"].read_by is None
    assert found["role_arn"].read_by is None


def test_names_policies_and_buckets_are_not_asked_for(terraform: list[ReviewedUnknown]) -> None:
    asked = {(u.address, u.attribute) for u in terraform if u.read_by is not None}
    assert asked == {(None, None)}  # the two variables; each stands for what reads it
    others = {u.attribute for u in terraform if u.address is not None}
    assert others <= {"s3_bucket"}


def test_a_secret_is_never_asked_for(terraform: list[ReviewedUnknown]) -> None:
    (password,) = [u for u in terraform if u.variable == "db_password"]
    assert password.secret
    assert not password.fillable
    assert password.read_by is None


def test_parameters_of_a_template(tmp_path: Path) -> None:
    found = {u.variable: u for u in _reviewed(tmp_path, "t.yaml", CLOUDFORMATION) if u.variable}
    assert {name for name, u in found.items() if u.read_by == "price"} <= {
        "InstanceType",
        "AWS::Region",
    }
    assert found["InstanceType"].read_by == "price"
    assert found["WazuhApiSecretArn"].secret
    assert found["RoleArn"].read_by is None


def test_each_value_is_told_once(terraform: list[ReviewedUnknown]) -> None:
    keys = [(u.address, u.attribute, u.variable) for u in terraform]
    assert len(keys) == len(set(keys))


def test_a_scenario_brings_its_own_usage_figures(tmp_path: Path) -> None:
    scenario = Scenario(name="s", usage={"twingate_account.plan": {"access_users": 12}})
    assert "usage" not in Scenario(name="s").model_dump(mode="json")  # hashes stay as they were
    (tmp_path / "main.tf").write_text(
        'resource "twingate_remote_network" "a" { name = "a" }', encoding="utf-8"
    )
    evaluator = Evaluator(catalog(), price_source(tmp_path), LibraryBenchmarks([]))
    stack = parse_stack(tmp_path, ParseOptions())
    found = evaluator.evaluate(stack, scenario, None, with_sweep=False)
    assert found.estimate.totals.total_usd == Decimal(60)  # 12 people on Teams
    assert found.estimate.worked_out is None
