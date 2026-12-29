"""One line for each cause, what to do about it, and who made the change."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from support.platform_prices import catalog
from support.running import SHOP, asset, code, shop_map, write

from stackweight.graph.build import build_graph
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.security import SecurityMap, State, read_cloudg, read_state, security_map
from stackweight.security.model import LiveApplied, LiveRule, SecurityProblem
from stackweight.security.state import with_state

ACCOUNT = "123456789012"
MACHINE = f"arn:aws:ec2:eu-west-1:{ACCOUNT}:instance/i-1"
GROUP = f"arn:aws:ec2:eu-west-1:{ACCOUNT}:security-group/sg-1"
DATABASE = f"arn:aws:rds:eu-west-1:{ACCOUNT}:db:orders"
CODE = """
provider "aws" { region = "eu-west-1" }
resource "aws_security_group" "web" {
  name = "web"
  ingress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["10.0.0.0/8"]
  }
}
resource "aws_instance" "web" {
  instance_type          = "t3.small"
  vpc_security_group_ids = [aws_security_group.web.id]
  tags                   = { Name = "web" }
}
"""


def one(found: SecurityMap, start: str) -> SecurityProblem:
    [match] = [p for p in found.problems if p.key.startswith(start)]
    return match


# -- the shop: 8 changes by hand -------------------------------------------------------------


@pytest.fixture(scope="module")
def changed() -> SecurityMap:
    graph = build_graph(parse_stack(SHOP, ParseOptions()), catalog())
    return security_map(
        graph, with_state(read_cloudg(SHOP / "changed"), read_state(SHOP / "state.json"))
    )


def test_eight_changes_by_hand_are_eight_problems(changed: SecurityMap) -> None:
    assert [(p.action, p.key) for p in changed.problems] == [
        ("now", "firewall:aws_security_group.db"),
        ("now", "rights:aws_iam_role.api"),
        ("now", "firewall:aws_security_group.api"),
        ("now", "open:aws_s3_bucket.media"),
        ("soon", f"not_in_code:{changed.not_in_code[0].id}"),
        ("look", "setting:aws_instance.api:instance_type:m5.4xlarge"),
        ("look", "firewall:aws_security_group.alb"),
        ("look", "missing:aws_sqs_queue.orders"),
    ]
    assert changed.counts.problems == {"now": 4, "soon": 1, "look": 3}


def test_every_line_on_the_code_belongs_to_a_problem(changed: SecurityMap) -> None:
    differences = {n for p in changed.problems for n in p.differences}
    findings = {n for p in changed.problems for n in p.findings}
    ways = {n for p in changed.problems for n in p.paths}
    assert differences == set(range(len(changed.differences)))
    assert ways == set(range(len(changed.paths)))
    left = [f for n, f in enumerate(changed.findings) if n not in findings]
    assert [f.address for f in left] == [None]  # the administrator, where two ways end


def test_the_open_database_reads_like_one_thing(changed: SecurityMap) -> None:
    worst = changed.problems[0]
    assert worst.title == "aws_db_instance.main is open to the internet on port 5432."
    assert worst.origin == "by_hand"
    assert worst.sure
    assert worst.why == [
        "aws_security_group.db lets in anyone on port 5432, and the code does not.",
        "aws_db_instance.main holds data.",
    ]
    assert worst.fix == "Take the rule for anyone on port 5432 out of aws_security_group.db."


def test_what_leads_to_every_right_comes_first(changed: SecurityMap) -> None:
    machines = one(changed, "firewall:aws_security_group.api")
    assert machines.resources == [
        *("aws_instance.api[0]", "aws_instance.api[1]", "aws_security_group.api")
    ]
    assert machines.names == ["debug-box"]
    assert any("administrator" in w for w in machines.why)
    role = one(changed, "rights:")
    assert role.why == [
        "With it, the role may do everything.",
        "The internet gets to it through aws_instance.api[0].",
    ]


def test_an_opening_that_something_else_closes_says_what(changed: SecurityMap) -> None:
    front = one(changed, "firewall:aws_security_group.alb")
    assert front.why == [
        "Only this keeps aws_lb.public closed: it does not listen on 80, which its firewall lets "
        "in.",
        "It no longer lets in anyone on port 443.",
    ]


def test_without_a_state_nobody_is_named() -> None:
    assert {p.origin for p in shop_map("changed").problems} == {None}
    assert shop_map("clean").problems == []


# -- code, state and cloud ------------------------------------------------------------------


def mapped(
    folder: Path, text: str, rows: list[dict[str, Any]], state: State | None = None
) -> SecurityMap:
    graph = code(folder / "code", text)
    live = read_cloudg(write(folder / "cloud", rows))
    return security_map(graph, with_state(live, state) if state is not None else live)


def web(size: str = "t3.small", ports: tuple[int, ...] = (443,)) -> list[dict[str, Any]]:
    rules = [
        {
            "IpProtocol": "tcp",
            "FromPort": p,
            "ToPort": p,
            "IpRanges": [{"CidrIp": "10.0.0.0/8"}],
        }
        for p in ports
    ]
    return [
        asset("aws", GROUP, "web", group_id="sg-1", ingress_rules=rules),
        asset("aws", MACHINE, "web", instance_type=size, security_groups=["sg-1"]),
    ]


@pytest.mark.parametrize(
    ("in_state", "running", "origin", "action"),
    [
        ("t3.small", "m5.large", "by_hand", "look"),
        ("m5.large", "m5.large", "not_applied", "fine"),
        ("t3.large", "m5.large", "both", "look"),
        (None, "m5.large", None, "look"),
    ],
)
def test_the_state_tells_who_changed_a_setting(
    tmp_path: Path, in_state: str | None, running: str, origin: str | None, action: str
) -> None:
    applied = LiveApplied(settings={"instance_type": in_state} if in_state else {})
    state = State({"aws_instance.web": ["i-1"]}, {"aws_instance.web": applied})
    found = one(mapped(tmp_path, CODE, web(running), state), "setting:")
    assert (found.origin, found.action) == (origin, action)


def rule(port: int) -> LiveRule:
    return LiveRule(source="10.0.0.0/8", kind="address", ports=str(port), protocol="tcp")


@pytest.mark.parametrize(
    ("applied", "origin"),
    [
        (LiveApplied(inline=[rule(443)]), "by_hand"),
        (LiveApplied(rules=[rule(443), rule(22)]), "not_applied"),
        (LiveApplied(inline=[rule(443), rule(22)]), None),
    ],
)
def test_the_state_tells_who_opened_a_firewall(
    tmp_path: Path, applied: LiveApplied, origin: str | None
) -> None:
    state = State({}, {"aws_security_group.web": applied})
    found = one(mapped(tmp_path, CODE, web(ports=(443, 22)), state), "firewall:")
    assert found.origin == origin
    assert found.action == "look"
    assert "aws_instance.web is behind it." in found.why


@pytest.mark.parametrize(
    ("known", "origin", "action"), [(True, "by_hand", "look"), (False, "not_applied", "fine")]
)
def test_the_state_tells_whether_something_missing_ever_ran(
    tmp_path: Path, known: bool, origin: str, action: str
) -> None:
    queue = 'resource "aws_sqs_queue" "jobs" { name = "jobs" }'
    state = State({}, {"aws_sqs_queue.jobs": LiveApplied()} if known else {})
    found = one(mapped(tmp_path, CODE + queue, web(), state), "missing:")
    assert (found.origin, found.action) == (origin, action)


def test_an_old_state_is_said_and_makes_no_difference(tmp_path: Path) -> None:
    applied = LiveApplied(settings={"instance_type": "t2.micro"})
    found = mapped(tmp_path, CODE, web(), State({}, {"aws_instance.web": applied}))
    assert found.problems == []
    assert any(g.startswith("The Terraform state is old: 1 setting is") for g in found.gaps)


def test_only_what_the_map_needs_is_taken_from_a_state() -> None:
    state = read_state(SHOP / "state.json")
    assert state.applied["aws_security_group.db"].inline == [
        LiveRule(source="aws_security_group.api", kind="group", ports="5432", protocol="tcp")
    ]
    assert state.applied["aws_security_group.api"].rules == [
        LiveRule(source="aws_security_group.alb", kind="group", ports="8080", protocol="tcp")
    ]
    assert state.applied["aws_iam_role.api"].policies == ["media"]
    assert set(state.applied["aws_db_instance.main"].settings) == {
        *("instance_class", "engine", "engine_version", "multi_az"),
        *("publicly_accessible", "storage_encrypted"),
    }


# -- what comes first -----------------------------------------------------------------------


def test_a_port_for_few_that_the_code_opens_on_a_database(tmp_path: Path) -> None:
    text = """
provider "aws" { region = "eu-west-1" }
resource "aws_security_group" "db" {
  name = "db"
  ingress {
    from_port   = 5432
    to_port     = 5432
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}
resource "aws_db_instance" "orders" {
  identifier             = "orders"
  engine                 = "postgres"
  instance_class         = "db.t4g.micro"
  publicly_accessible    = true
  vpc_security_group_ids = [aws_security_group.db.id]
}
"""
    everyone = [
        {
            "IpProtocol": "tcp",
            "FromPort": 5432,
            "ToPort": 5432,
            "IpRanges": [{"CidrIp": "0.0.0.0/0"}],
        }
    ]
    subnet = f"arn:aws:ec2:eu-west-1:{ACCOUNT}:subnet/subnet-1"
    everything = {
        "RuleNumber": 1,
        "RuleAction": "allow",
        "Protocol": "-1",
        "CidrBlock": "0.0.0.0/0",
    }
    rows = [
        asset("aws", GROUP, "db", group_id="sg-1", ingress_rules=everyone),
        asset(
            *("aws", DATABASE, "orders"),
            publicly_accessible=True,
            security_groups=["sg-1"],
            subnets=["subnet-1"],
            engine="postgres",
            instance_class="db.t4g.micro",
        ),
        asset("aws", subnet, "a", vpc_id="vpc-1"),
        asset(
            *("aws", f"arn:aws:ec2:eu-west-1:{ACCOUNT}:route-table/rtb-1", "r"),
            routes=[{"DestinationCidrBlock": "0.0.0.0/0", "GatewayId": "igw-1", "State": "active"}],
            associations=[{"SubnetId": "subnet-1"}],
        ),
        asset(
            *("aws", f"arn:aws:ec2:eu-west-1:{ACCOUNT}:network-acl/acl-1", "n"),
            entries=[{**everything, "Egress": True}, {**everything, "Egress": False}],
            associations=[{"SubnetId": "subnet-1"}],
        ),
    ]
    [found] = mapped(tmp_path, text, rows).problems
    assert (found.action, found.title) == (
        "soon",
        "aws_db_instance.orders is open to the internet on port 5432.",
    )
    assert found.fix == "Let in only the addresses that need it, in the code."


def test_what_is_not_known_says_what_is_missing(tmp_path: Path) -> None:
    rows = [r for r in web() if r["arn"] != GROUP]
    rows[0]["metadata"]["public_ip"] = "198.51.100.7"
    found = one(mapped(tmp_path, CODE, rows), "unknown:")
    assert (found.action, found.sure) == ("look", False)
    assert found.title == "Nobody knows whether the internet reaches aws_instance.web."
    assert found.missing


def test_a_claim_that_nobody_checked_is_not_sure(tmp_path: Path) -> None:
    rows = web()
    claim = {
        "resource_id": rows[1]["id"],
        "source_finding_id": "ec2_imdsv2",
        "severity": "HIGH",
        "title": "Metadata service version 1 is on",
        "remediation": "Ask for version 2.",
    }
    graph = code(tmp_path / "code", CODE)
    live = read_cloudg(write(tmp_path / "cloud", rows, findings={"findings": [claim]}))
    found = one(security_map(graph, live), "finding:")
    assert (found.action, found.sure, found.fix) == ("look", False, "Ask for version 2.")
    assert found.missing == ["nothing here checked it"]
