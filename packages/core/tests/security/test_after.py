"""What a fix takes away from the rest of the stack."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from support.running import asset, code, write

from stackweight.security import read_cloudg, security_map
from stackweight.security.model import SecurityProblem

HERE = "arn:aws:{}:eu-west-1:123456789012:{}"
ANYONE = {"IpRanges": [{"CidrIp": "0.0.0.0/0"}]}
NEAR = {"IpRanges": [{"CidrIp": "10.0.1.0/24"}]}
FROM_API = {"UserIdGroupPairs": [{"GroupId": "sg-api"}]}
RULE = """
  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.api.id]
    cidr_blocks     = ["10.0.1.0/24"]
  }
"""
CODE = """
provider "aws" {{ region = "eu-west-1" }}
resource "aws_security_group" "api" {{ name = "api" }}
resource "aws_security_group" "db" {{
  name = "db"
  {rule}
}}
resource "aws_db_instance" "main" {{
  identifier             = "main"
  engine                 = "postgres"
  instance_class         = "db.t4g.medium"
  allocated_storage      = 20
  publicly_accessible    = true
  vpc_security_group_ids = [aws_security_group.db.id]
}}
resource "aws_launch_template" "api" {{
  user_data = {uses}
}}
resource "aws_instance" "api" {{
  instance_type          = "t3.small"
  vpc_security_group_ids = [aws_security_group.api.id]
  tags                   = {{ Name = "api" }}
  launch_template {{ id = aws_launch_template.api.id }}
}}
"""


def problem(
    folder: Path, *rules: dict[str, Any], ruled: bool, uses: bool, api: Any
) -> SecurityProblem:
    """Return the problem of a database that somebody opened to everybody on 5432."""
    text = CODE.format(
        rule=RULE if ruled else "",
        uses='"DB=${aws_db_instance.main.address}"' if uses else '"nothing"',
    )
    port = {"IpProtocol": "tcp", "FromPort": 5432, "ToPort": 5432}
    subnet = HERE.format("ec2", "subnet/subnet-1")
    gateway = {"DestinationCidrBlock": "0.0.0.0/0", "GatewayId": "igw-1", "State": "active"}
    allow = {"RuleNumber": 100, "RuleAction": "allow", "Protocol": "-1", "CidrBlock": "0.0.0.0/0"}
    rows = [
        asset("aws", HERE.format("ec2", "security-group/sg-api"), "api", ingress_rules=[]),
        asset(
            "aws",
            HERE.format("ec2", "security-group/sg-db"),
            "db",
            ingress_rules=[{**port, **r} for r in (ANYONE, *rules)],
        ),
        asset(
            "aws",
            HERE.format("rds", "db:main"),
            "main",
            security_groups=["sg-db"],
            publicly_accessible=True,
            subnet_ids=["subnet-1"],
        ),
        asset(
            "aws",
            HERE.format("ec2", "instance/i-1"),
            "api",
            subnet_id="subnet-1",
            **({} if api is None else {"security_groups": api}),
        ),
        asset("aws", subnet, "one", cidr_block="10.0.1.0/24", vpc_id="vpc-1"),
        asset(
            "aws",
            HERE.format("ec2", "route-table/rtb-1"),
            "routes",
            routes=[gateway],
            associations=[{"SubnetId": "subnet-1"}],
        ),
        asset(
            "aws",
            HERE.format("ec2", "network-acl/acl-1"),
            "acl",
            entries=[{**allow, "Egress": e} for e in (True, False)],
            associations=[{"SubnetId": "subnet-1"}],
        ),
    ]
    live = read_cloudg(write(folder / "cloud", rows))
    found = security_map(code(folder / "code", text), live)
    [match] = [p for p in found.problems if p.key == "firewall:aws_security_group.db"]
    assert match.action == "now"
    return match


ONLY = "aws_instance.api gets to aws_db_instance.main on port 5432 only because of this rule."
TAKE = "ake the rule for anyone on port 5432 out of aws_security_group.db."


@pytest.mark.parametrize("still", [FROM_API, NEAR])
def test_a_user_with_a_rule_of_its_own_keeps_getting_in(
    tmp_path: Path, still: dict[str, Any]
) -> None:
    found = problem(tmp_path, still, ruled=True, uses=True, api=["sg-api"])
    assert (found.breaks, found.keeps) == ([], "aws_instance.api still gets in.")
    assert found.fix is not None
    assert "first" not in found.fix


def test_a_rule_of_the_code_that_is_gone_comes_back_first(tmp_path: Path) -> None:
    found = problem(tmp_path, ruled=True, uses=False, api=["sg-api"])
    assert found.breaks == [ONLY]
    assert found.fix == f"Put back the code's rule for aws_instance.api first. Then t{TAKE}"


def test_who_uses_it_without_a_rule_gets_one_first(tmp_path: Path) -> None:
    """The service works only since somebody opened the database to everybody."""
    found = problem(tmp_path, ruled=False, uses=True, api=["sg-api"])
    assert found.breaks == [ONLY]
    assert found.fix == f"Add a rule for aws_instance.api first. Then t{TAKE}"


def test_who_can_not_be_told_may_need_it(tmp_path: Path) -> None:
    found = problem(tmp_path, ruled=False, uses=True, api=None)
    assert found.breaks == [
        "aws_instance.api may need this rule to get to aws_db_instance.main on port 5432."
    ]
    assert found.fix == f"T{TAKE}"


def test_nobody_uses_it(tmp_path: Path) -> None:
    found = problem(tmp_path, ruled=False, uses=False, api=["sg-api"])
    assert (found.breaks, found.keeps) == ([], None)
