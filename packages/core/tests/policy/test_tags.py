"""Rules about tags: reading them, and holding them against code in every framework."""

from pathlib import Path

import pytest

from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.policy.tags import TagRuleError, check_tags, idle, parse_tag_rule


def read(folder: Path) -> ParsedStack:
    return parse_stack(folder, ParseOptions())


def wrong(folder: Path, *rules: str) -> dict[str, list[str]]:
    """Return what is wrong by the type and name of the resource."""
    found = check_tags([parse_tag_rule(r) for r in rules], read(folder))
    return {f"{u.type}.{u.address.rpartition('.')[2]}": list(u.problems) for u in found}


def write(folder: Path, name: str, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")
    return folder


def test_reading_rules() -> None:
    assert parse_tag_rule(" owner ").values == ()
    rule = parse_tag_rule("env = prod | staging-* for aws_db_*, aws_instance")
    assert (rule.key, rule.values) == ("env", ("prod", "staging-*"))
    assert rule.types == ("aws_db_*", "aws_instance")
    assert rule.covers("aws_db_instance")
    assert not rule.covers("aws_s3_bucket")
    assert parse_tag_rule("team:cost centre").key == "team:cost centre"
    assert parse_tag_rule("kubernetes.io/name=a=b").values == ("a=b",)


@pytest.mark.parametrize(
    "text", ["", "=prod", "env=", "env=prod|", "a|b", "for aws_instance", "owner for", "x" * 513]
)
def test_what_is_no_rule(text: str) -> None:
    with pytest.raises(TagRuleError, match="is not a rule about a tag"):
        parse_tag_rule(text)


TERRAFORM = """
provider "aws" {
  region = "eu-west-1"
  default_tags { tags = { team = "shop", env = "test" } }
}
variable "owner" {}
resource "aws_instance" "tagged" {
  instance_type = "m6i.large"
  tags = { owner = "ana", env = "prod" }
}
resource "aws_instance" "many" {
  count = 3
  instance_type = "m6i.large"
}
resource "aws_sqs_queue" "asked" { tags = { owner = var.owner } }
resource "aws_sqs_queue" "empty" { tags = { owner = " " } }
resource "aws_sqs_queue" "capital" { tags = { Owner = "ana" } }
resource "aws_autoscaling_group" "fleet" {
  max_size = 2
  min_size = 1
  tag {
    key                 = "owner"
    value               = "ana"
    propagate_at_launch = true
  }
}
resource "aws_route" "no_tags_at_all" { route_table_id = "rtb-1" }
resource "random_id" "other" { byte_length = 4 }
"""


def test_terraform(tmp_path: Path) -> None:
    write(tmp_path, "main.tf", TERRAFORM)
    assert wrong(tmp_path, "owner", "team") == {
        "aws_instance.many[0]": ["no owner tag"],
        "aws_sqs_queue.empty": ["owner is empty"],
        "aws_sqs_queue.capital": ["Owner instead of owner"],
        # A group gets none of the provider's own tags.
        "aws_autoscaling_group.fleet": ["no team tag"],
    }
    values = wrong(tmp_path, "env=prod|staging for aws_instance", "owner=ana for aws_sqs_queue")
    assert values["aws_instance.many[0]"] == ["env is test, not prod or staging"]
    assert "aws_instance.tagged" not in values
    assert values["aws_sqs_queue.asked"][0].startswith("owner is not known: ")
    rules = [parse_tag_rule("owner for aws_instance")]
    (many,) = check_tags(rules, read(tmp_path))
    assert many.said == "many-1 and 2 more like it (main.tf:11): no owner tag"


def test_tags_nobody_can_read_do_not_pass(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tf",
        'variable "tags" {}\nprovider "aws" {\n  region = "eu-west-1"\n'
        "  default_tags { tags = var.tags }\n}\n"
        'resource "aws_sqs_queue" "a" { tags = { owner = "ana" } }\n'
        'resource "aws_sqs_queue" "b" {}\n',
    )
    found = wrong(tmp_path, "owner")
    assert list(found) == ["aws_sqs_queue.b"]
    assert found["aws_sqs_queue.b"][0].startswith("its tags are not known: ")


def test_google_and_azure(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tf",
        """
provider "google" { default_labels = { team = "shop" } }
resource "google_compute_instance" "a" {
  machine_type = "e2-small"
  tags         = ["web"]
  labels       = { owner = "ana" }
}
resource "google_container_cluster" "b" { resource_labels = { owner = "ana" } }
resource "google_sql_database_instance" "c" {
  settings {
    tier        = "db-f1-micro"
    user_labels = { owner = "ana" }
  }
}
resource "google_sql_database_instance" "d" {
  settings { tier = "db-f1-micro" }
}
resource "azurerm_resource_group" "e" {
  name     = "e"
  location = "westeurope"
  tags     = { OWNER = "ana" }
}
resource "azurerm_subnet" "f" { name = "f" }
""",
    )
    assert wrong(tmp_path, "Owner", "team for google_*") == {
        "google_sql_database_instance.d": ["no Owner label"]
    }


def test_cloudformation(tmp_path: Path) -> None:
    write(
        tmp_path,
        "template.yaml",
        """
AWSTemplateFormatVersion: "2010-09-09"
Transform: AWS::Serverless-2016-10-31
Parameters:
  Env: {Type: String}
Resources:
  Alarm:
    Type: AWS::CloudWatch::CompositeAlarm
    Properties:
      AlarmRule: ALARM(x)
      Tags: [{Key: CostCenter, Value: "1"}, {Key: env, Value: !Ref Env}]
  Queue:
    Type: AWS::Batch::JobQueue
    Properties: {Priority: 1, Tags: {CostCenter: "1"}}
  Files:
    Type: AWS::EFS::FileSystem
    Properties:
      FileSystemTags: [{Key: CostCenter, Value: "1"}]
  Template:
    Type: AWS::EC2::LaunchTemplate
    Properties:
      LaunchTemplateData: {InstanceType: m6i.large}
      TagSpecifications: [{ResourceType: launch-template, Tags: [{Key: CostCenter, Value: "1"}]}]
  Profile:
    Type: AWS::IAM::InstanceProfile
    Properties: {Roles: [a]}
  Group:
    Type: AWS::RDS::DBParameterGroup
    Properties: {Family: postgres17, Description: x}
  Nightly:
    Type: AWS::Serverless::Function
    Properties:
      Handler: a.b
      Runtime: python3.13
      InlineCode: x
      Tags: {CostCenter: "1"}
      Events:
        Night: {Type: Schedule, Properties: {Schedule: rate(1 day)}}
""",
    )
    assert wrong(tmp_path, "CostCenter") == {"aws_db_parameter_group.Group": ["no CostCenter tag"]}
    (env,) = wrong(tmp_path, "env=prod for aws_cloudwatch_*_alarm").values()
    assert env[0].startswith("env is not known: ")


def test_ansible(tmp_path: Path) -> None:
    write(
        tmp_path,
        "site.yml",
        """
- hosts: localhost
  tasks:
    - name: Balancer
      amazon.aws.elb_application_lb:
        name: web
        subnets: [a, b]
        tags: {owner: ana}
        listeners: [{Protocol: HTTP, Port: 80, DefaultActions: []}]
    - name: Fleet
      amazon.aws.autoscaling_group:
        name: fleet
        min_size: 1
        max_size: 2
        region: eu-west-1
        tags: [{owner: ana, propagate_at_launch: false}, {env: prod}]
    - name: Files
      amazon.aws.s3_bucket: {name: files}
""",
    )
    assert wrong(tmp_path, "owner", "env for aws_autoscaling_group") == {
        "aws_s3_bucket.aws_s3_bucket": ["no owner tag"]
    }


def test_kubernetes(tmp_path: Path) -> None:
    write(
        tmp_path,
        "shop.yaml",
        """
apiVersion: v1
kind: ConfigMap
metadata: {name: a, labels: {owner: ana}}
---
apiVersion: v1
kind: ConfigMap
metadata: {name: b}
""",
    )
    assert list(wrong(tmp_path, "owner").values()) == [["no owner label"]]
    assert wrong(tmp_path, "owner for aws_*") == {}


def test_a_type_nobody_knows_is_told(tmp_path: Path) -> None:
    stack = read(write(tmp_path, "main.tf", TERRAFORM))
    rules = [parse_tag_rule("a for aws_db_*, aws_dbb, kubernetes_job, aws_route")]
    assert idle(rules, stack) == ["aws_dbb"]
    assert check_tags([], stack) == []
