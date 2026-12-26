"""Arguments of cloud modules that decide what a resource costs, and what modules make besides."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from stackweight.parsers.ansible.parser import AnsibleParser
from stackweight.parsers.base import ParseOptions


def parse(root: Path, tasks: str) -> ParsedStack:
    """Parse one play with ``tasks``."""
    head = "- hosts: localhost\n  vars: {size: 40}\n  tasks:\n"
    (root / "site.yml").write_text(head + tasks, encoding="utf-8")
    return AnsibleParser().parse(root, ParseOptions())


def one(stack: ParsedStack, type_: str) -> Resource:
    """The only resource of a type."""
    (found,) = [r for r in stack.resources if r.type == type_]
    return found


def values(resource: Resource) -> dict[str, Any]:
    """The values of a resource's attributes."""
    return {name: value.value for name, value in resource.attributes.items()}


def test_every_volume_of_an_instance_counts(tmp_path: Path) -> None:
    server = one(
        parse(
            tmp_path,
            """\
    - amazon.aws.ec2_instance:
        name: web
        instance_type: m6i.large
        volumes:
          - {device_name: /dev/sdf, ebs: {volume_size: '{{ size }}', volume_type: io2, iops: 900}}
          - {device_name: /dev/xvda, ebs: {volume_size: 20, volume_type: gp3}}
          - {device_name: /dev/sdg, virtual_name: ephemeral0}
          - {device_name: /dev/sdh, ebs: {volume_size: 500}}
""",
        ),
        "aws_instance",
    )
    assert values(server)["root_block_device"] == [{"volume_size": 20, "volume_type": "gp3"}]
    assert values(server)["ebs_block_device"] == [
        {"device_name": "/dev/sdf", "volume_size": 40, "volume_type": "io2", "iops": 900},
        {"device_name": "/dev/sdh", "volume_size": 500},
    ]


@pytest.mark.parametrize(
    ("device", "root", "others"),
    [("/dev/sda1", True, False), ("disk", True, False), ("/dev/sdb", False, True)],
)
def test_which_volume_is_the_root(tmp_path: Path, device: str, root: bool, others: bool) -> None:
    volume = f"{{device_name: {device}, ebs: {{volume_size: 9}}}}"
    tasks = f"    - amazon.aws.ec2_instance: {{instance_type: t3.micro, volumes: [{volume}]}}\n"
    got = values(one(parse(tmp_path, tasks), "aws_instance"))
    assert (got.get("root_block_device") is not None) is root
    assert (got.get("ebs_block_device") is not None) is others


def test_what_else_changes_the_price_of_an_instance(tmp_path: Path) -> None:
    tasks = """\
    - amazon.aws.ec2_instance:
        instance_type: t3.micro
        subnet_id: subnet-0123456789abcdef0
        detailed_monitoring: true
        placement: {tenancy: dedicated}
        cpu_credit_specification: standard
        network_interfaces: [{assign_public_ip: true}]
        resource_tags: {a: b}
"""
    got = values(one(parse(tmp_path, tasks), "aws_instance"))
    assert got["monitoring"] is True and got["tenancy"] == "dedicated"
    assert got["credit_specification"] == [{"cpu_credits": "standard"}]
    assert got["associate_public_ip_address"] is True
    assert got["subnet_id"] == "subnet-0123456789abcdef0"
    assert got["tags"] == {"a": "b"}


def test_database_arguments_and_their_other_names(tmp_path: Path) -> None:
    tasks = """\
    - amazon.aws.rds_instance:
        {instance_id: a, class: db.t4g.medium, engine: postgres, storage_type: gp3, iops: 13000,
         storage_throughput: 600, license_model: postgresql-license, username: app}
    - amazon.aws.rds_cluster: {cluster_id: c, engine: aurora-mysql, storage_type: aurora-iopt1}
    - amazon.aws.rds_instance:
        {id: c1, instance_type: db.r6g.large, engine: aurora-mysql, db_cluster_identifier: c}
"""
    stack = parse(tmp_path, tasks)
    got = values(one(stack, "aws_db_instance"))
    assert (got["identifier"], got["instance_class"]) == ("a", "db.t4g.medium")
    assert (got["iops"], got["storage_throughput"]) == (13000, 600)
    assert (got["license_model"], got["username"]) == ("postgresql-license", "app")
    assert values(one(stack, "aws_rds_cluster"))["storage_type"] == "aurora-iopt1"
    member = one(stack, "aws_rds_cluster_instance")
    assert values(member)["instance_class"] == "db.r6g.large"
    linked = [e.target for e in stack.edges if e.source == member.address]
    assert linked == [one(stack, "aws_rds_cluster").address]


def test_a_nat_gateway_without_an_address_makes_one(tmp_path: Path) -> None:
    tasks = "    - amazon.aws.ec2_vpc_nat_gateway: {subnet_id: subnet-0123456789abcdef0%s}\n"
    stack = parse(tmp_path, tasks % "")
    assert values(one(stack, "aws_eip")) == {"domain": "vpc"}
    for given in (", allocation_id: eipalloc-01234567", ", connectivity_type: private"):
        assert [r.type for r in parse(tmp_path, tasks % given).resources] == ["aws_nat_gateway"]


def test_functions_queues_and_node_groups(tmp_path: Path) -> None:
    tasks = """\
    - amazon.aws.lambda: {name: f, architectures: arm64}
    - community.aws.sqs_queue: {name: q, receive_message_wait_time_seconds: 20}
    - community.aws.eks_nodegroup: {name: n, cluster_name: k}
"""
    stack = parse(tmp_path, tasks)
    assert values(one(stack, "aws_lambda_function"))["architectures"] == ["arm64"]
    assert values(one(stack, "aws_sqs_queue"))["receive_wait_time_seconds"] == 20
    nodes = values(one(stack, "aws_eks_node_group"))
    assert nodes["scaling_config"] == [{"min_size": 1, "max_size": 2, "desired_size": 1}]
