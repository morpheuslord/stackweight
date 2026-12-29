"""Telling which running resource is which, and saying so when nothing does."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.running import asset, code, edge, told, write

from stackweight.security import SecurityMap, State, read_cloudg, security_map, with_state

EC2 = "arn:aws:ec2:eu-west-1:123456789012"
AWS = 'provider "aws" { region = "eu-west-1" }\n'


def machine(number: int, name: str = "web", **more: object) -> dict[str, object]:
    return asset("aws", f"{EC2}:instance/i-{number}", name, tags={"Name": name}, **more)


def mapped(tmp_path: Path, text: str, *rows: dict[str, object], **more: object) -> SecurityMap:
    graph = code(tmp_path / "code", AWS + text)
    return security_map(graph, read_cloudg(write(tmp_path / "cloud", rows, **more)))  # type: ignore[arg-type]


WEB = 'resource "aws_instance" "web" { tags = { Name = "web" } }\n'


def test_two_that_have_the_same_name_are_not_guessed_at(tmp_path: Path) -> None:
    found = mapped(tmp_path, WEB, machine(1), machine(2))
    web = found.of("aws_instance.web")
    assert web is not None
    assert web.state == "unsure"
    assert web.why == "2 running resources could be it, and nothing tells which one is"
    # Neither is called a resource that is not in the code.
    assert found.not_in_code == []
    assert found.counts.elsewhere == 2


def test_the_state_settles_what_a_name_cannot(tmp_path: Path) -> None:
    graph = code(tmp_path / "code", AWS + WEB)
    live = read_cloudg(write(tmp_path / "cloud", [machine(1), machine(2)]))
    found = security_map(graph, with_state(live, State({"aws_instance.web": ["i-2"]})))
    web = found.of("aws_instance.web")
    assert web is not None
    assert (web.id, web.found_by) == (f"{EC2}:instance/i-2", "state")


def test_machines_of_a_count_share_a_name_and_are_all_found(tmp_path: Path) -> None:
    text = 'resource "aws_instance" "web" {\n  count = 3\n  tags = { Name = "web" }\n}\n'
    found = mapped(tmp_path, text, machine(1), machine(2))
    assert [r.state for r in found.resources] == ["running", "running", "missing"]


def test_another_region_is_another_resource(tmp_path: Path) -> None:
    far = machine(1) | {"region": "us-east-1"}
    found = mapped(tmp_path, WEB, far, regions={"aws": ["eu-west-1"]})
    assert told(found) == [("missing", "aws_instance.web is in the code and does not run.")]


def test_nothing_is_called_missing_where_cloudg_did_not_look(tmp_path: Path) -> None:
    def why(folder: str, **more: object) -> str | None:
        other = asset("aws", "arn:aws:s3:::other", "other")
        web = mapped(tmp_path / folder, WEB, other, **more).of("aws_instance.web")
        assert web is not None
        assert web.state == "unsure"
        return web.why

    failed = {"aws": {"ec2": "FAILED", "s3": "SUCCESS"}}
    assert why("step", steps=failed) == "cloudg could not read all resources of this kind"
    away = {"aws": ["us-east-1"]}
    assert why("region", regions=away) == "cloudg did not read the region eu-west-1"


def test_a_failed_step_is_named_among_the_gaps(tmp_path: Path) -> None:
    steps = {"aws": {"ec2": "FAILED", "s3": "SUCCESS", "glue": "FAILED"}}
    found = mapped(tmp_path, WEB, machine(1), steps=steps)
    assert "cloudg could not read everything in 123456789012: ec2." in found.gaps
    assert any("--attack-paths" in gap for gap in found.gaps)


def test_another_cloud_was_not_read(tmp_path: Path) -> None:
    graph = code(tmp_path / "code", 'resource "google_storage_bucket" "b" { name = "b" }\n')
    live = read_cloudg(write(tmp_path / "cloud", [machine(1)]))
    [bucket] = security_map(graph, live).resources
    assert (bucket.state, bucket.why) == ("unsure", "cloudg did not read this provider")


def test_something_without_a_name_is_found_by_its_links(tmp_path: Path) -> None:
    text = """
resource "aws_vpc" "main" {
  cidr_block = "10.0.0.0/16"
  tags = { Name = "shop" }
}
resource "aws_subnet" "a" {
  vpc_id     = aws_vpc.main.id
  cidr_block = "10.0.1.0/24"
}
resource "aws_subnet" "b" {
  vpc_id     = aws_vpc.main.id
  cidr_block = "10.0.2.0/24"
}
"""
    vpc, one, two = f"{EC2}:vpc/vpc-1", f"{EC2}:subnet/subnet-1", f"{EC2}:subnet/subnet-2"
    rows = [
        asset("aws", vpc, "shop", tags={"Name": "shop"}, cidr_block="10.0.0.0/16"),
        asset("aws", one, "subnet-1", cidr_block="10.0.2.0/24"),
        asset("aws", two, "subnet-2", cidr_block="10.0.1.0/24"),
    ]
    links = [edge(vpc, one, "CONTAINS"), edge(vpc, two, "CONTAINS")]
    found = mapped(tmp_path, text, *rows, edges=links)
    assert {r.address: (r.id, r.found_by) for r in found.resources} == {
        "aws_vpc.main": (vpc, "name"),
        "aws_subnet.a": (two, "links"),
        "aws_subnet.b": (one, "links"),
    }
    assert found.differences == []


def test_one_without_a_name_or_links_is_unsure(tmp_path: Path) -> None:
    row = asset("aws", f"{EC2}:instance/i-1", "i-1")
    found = mapped(tmp_path, 'resource "aws_instance" "web" { ami = "ami-1" }\n', row)
    [web] = found.resources
    assert web.state == "unsure"
    assert (
        web.why == "it has no name in the code, and nothing it is linked to tells which one it is"
    )


def test_a_cloudformation_stack_names_its_resources(tmp_path: Path) -> None:
    template = """
AWSTemplateFormatVersion: "2010-09-09"
Resources:
  Jobs:
    Type: AWS::SQS::Queue
  Other:
    Type: AWS::SQS::Queue
"""
    tags = {
        "aws:cloudformation:stack-name": "shop",
        "aws:cloudformation:logical-id": "Jobs",
    }
    queue = "arn:aws:sqs:eu-west-1:123456789012:shop-Jobs-1A2B"
    graph = code(tmp_path / "code", template, "template.yaml")
    live = read_cloudg(write(tmp_path / "cloud", [asset("aws", queue, "q", tags=tags)]))
    found = {r.address: (r.state, r.found_by) for r in security_map(graph, live).resources}
    assert ("running", "stack") in found.values()


@pytest.mark.parametrize(
    ("tags", "holder"),
    [
        ({"aws:autoscaling:groupName": "web"}, True),
        ({"kubernetes.io/cluster/shop": "owned"}, True),
        ({"owner": "kim"}, False),
    ],
)
def test_what_a_group_or_a_cluster_starts_is_not_drift(
    tmp_path: Path, tags: dict[str, str], holder: bool
) -> None:
    network = 'resource "aws_vpc" "main" { tags = { Name = "shop" } }\n'
    vpc = f"{EC2}:vpc/vpc-1"
    rows = [
        asset("aws", vpc, "shop", tags={"Name": "shop"}),
        asset("aws", f"{EC2}:instance/i-1", "node", tags=tags),
    ]
    found = mapped(tmp_path, network, *rows, edges=[edge(vpc, f"{EC2}:instance/i-1", "CONTAINS")])
    assert bool(found.not_in_code) is not holder
