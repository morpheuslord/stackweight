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


def test_azure_virtual_machine_with_what_the_module_makes(tmp_path: Path) -> None:
    tasks = """\
    - azure.azcollection.azure_rm_resourcegroup: {name: rg, location: westeurope}
    - azure.azcollection.azure_rm_virtualmachine:
        resource_group: rg
        name: vm
        vm_size: Standard_D2s_v5
        disk_caching: ReadWrite
        priority: Spot
        data_disks:
          - {lun: 0, disk_size_gb: '{{ size }}', managed_disk_type: Premium_LRS}
          - {lun: 1, managed_disk_id: /subscriptions/x}
          - {lun: 2, disk_size_gb: 64}
%s"""
    stack = parse(tmp_path, tasks % "")
    server = values(one(stack, "azurerm_linux_virtual_machine"))
    assert server["os_disk"][0]["caching"] == "ReadWrite" and server["priority"] == "Spot"
    disks = [r for r in stack.resources if r.type == "azurerm_managed_disk"]
    sizes = [(values(d)["storage_account_type"], values(d)["disk_size_gb"]) for d in disks]
    assert sizes == [("Premium_LRS", 40), ("Standard_LRS", 64)]
    address = one(stack, "azurerm_public_ip")
    assert values(address) == {"allocation_method": "Static", "sku": "Standard"}
    assert {r.placement.region.value for r in (*disks, address)} == {"westeurope"}
    for given in ("network_interfaces: [nic]", "public_ip_allocation: Disabled"):
        types = {r.type for r in parse(tmp_path, tasks % f"        {given}\n").resources}
        assert "azurerm_public_ip" not in types


def test_azure_names_as_the_modules_write_them(tmp_path: Path) -> None:
    tasks = """\
    - azure.azcollection.azure_rm_virtualnetwork:
        {resource_group: rg, name: net, address_prefixes: [10.0.0.0/16]}
    - azure.azcollection.azure_rm_subnet:
        {resource_group: rg, name: sub, virtual_network: net, address_prefix: 10.0.1.0/24}
    - azure.azcollection.azure_rm_publicipaddress:
        {resource_group: rg, name: ip, sku: standard, allocation_method: static, version: ipv4}
    - azure.azcollection.azure_rm_loadbalancer:
        resource_group: rg
        name: lb
        sku: Standard
        frontend_ip_configurations: [{name: f, public_ip_address: ip}]
"""
    stack = parse(tmp_path, tasks)
    assert values(one(stack, "azurerm_virtual_network"))["address_space"] == ["10.0.0.0/16"]
    assert values(one(stack, "azurerm_subnet"))["address_prefixes"] == ["10.0.1.0/24"]
    address = one(stack, "azurerm_public_ip")
    got = values(address)
    assert (got["sku"], got["allocation_method"], got["ip_version"]) == (
        "Standard",
        "Static",
        "IPv4",
    )
    balancer = one(stack, "azurerm_lb")
    assert address.address in [e.target for e in stack.edges if e.source == balancer.address]


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        ("Standard_B1ms", "B_Standard_B1ms"),
        ("Standard_D2ds_v5", "GP_Standard_D2ds_v5"),
        ("Standard_E4ds_v5", "MO_Standard_E4ds_v5"),
        ("GP_Standard_D2s_v3", "GP_Standard_D2s_v3"),
    ],
)
def test_azure_postgresql_size_and_standby(tmp_path: Path, size: str, expected: str) -> None:
    tasks = f"""\
    - azure.azcollection.azure_rm_postgresqlflexibleserver:
        name: pg
        resource_group: rg
        sku: {{name: {size}, tier: GeneralPurpose}}
        high_availability: {{mode: %s}}
"""
    kind = "azurerm_postgresql_flexible_server"
    got = values(one(parse(tmp_path, tasks % "ZoneRedundant"), kind))
    assert got["sku_name"] == expected
    assert got["high_availability"] == [{"mode": "ZoneRedundant"}]
    got = values(one(parse(tmp_path, tasks % "Disabled"), kind))
    assert "high_availability" not in got


def test_google_instance_with_disks_gpu_and_public_address(tmp_path: Path) -> None:
    tasks = """\
    - google.cloud.gcp_compute_instance:
        name: vm
        zone: us-central1-a
        machine_type: n1-standard-2
        disks:
          - {boot: true, initialize_params: {source_image: debian, disk_size_gb: 10}}
          - {initialize_params: {disk_size_gb: '{{ size }}', disk_type: pd-ssd, disk_name: data}}
          - {source: {selfLink: projects/p/zones/z/disks/there}}
          - {type: SCRATCH, interface: NVME, initialize_params: {disk_type: local-ssd}}
        guest_accelerators: [{accelerator_type: nvidia-tesla-t4, accelerator_count: 2}]
        scheduling: {preemptible: true}
        network_interfaces: [{access_configs: [{name: External NAT, type: ONE_TO_ONE_NAT}]}]
"""
    stack = parse(tmp_path, tasks)
    server = values(one(stack, "google_compute_instance"))
    assert server["guest_accelerator"] == [{"type": "nvidia-tesla-t4", "count": 2}]
    assert server["scheduling"] == [{"preemptible": True}]
    assert server["scratch_disk"] == [{"interface": "NVME"}]
    assert server["network_interface"][0]["access_config"][0]["type"] == "ONE_TO_ONE_NAT"
    disk = one(stack, "google_compute_disk")
    got = values(disk)
    assert (got["name"], got["size"], got["type"]) == ("data", 40, "pd-ssd")
    assert (disk.placement.zone.value, disk.placement.region.value) == (
        "us-central1-a",
        "us-central1",
    )


def test_the_root_volume_of_a_launch_template_reaches_its_group(tmp_path: Path) -> None:
    tasks = """\
    - amazon.aws.ec2_launch_template:
        name: web
        instance_type: m6i.large
        block_device_mappings:
          - {device_name: /dev/xvda, ebs: {volume_size: 90, volume_type: gp3}}
"""
    got = values(one(parse(tmp_path, tasks), "aws_launch_template"))
    assert got["block_device_mappings"] == [
        {"device_name": "/dev/xvda", "ebs": [{"volume_size": 90, "volume_type": "gp3"}]}
    ]


def test_a_size_written_as_text_is_a_number(tmp_path: Path) -> None:
    tasks = """\
    - azure.azcollection.azure_rm_postgresqlflexibleserver:
        {name: pg, sku: {name: Standard_B1ms}, storage: {storage_size_gb: '64'}}
"""
    got = values(one(parse(tmp_path, tasks), "azurerm_postgresql_flexible_server"))
    assert got["storage_mb"] == 65536


def test_module_defaults_for_a_group_in_full(tmp_path: Path) -> None:
    site = """\
- hosts: localhost
  module_defaults:
    group/amazon.aws.aws: {region: eu-west-1}
    group/community.aws.aws: {region: eu-west-2}
  tasks:
    - amazon.aws.s3_bucket: {name: a}
    - community.aws.sqs_queue: {name: b}
"""
    (tmp_path / "site.yml").write_text(site, encoding="utf-8")
    stack = AnsibleParser().parse(tmp_path, ParseOptions())
    assert one(stack, "aws_s3_bucket").placement.region.value == "eu-west-1"
    assert one(stack, "aws_sqs_queue").placement.region.value == "eu-west-2"


def test_arguments_written_as_text_are_what_the_module_makes_of_them(tmp_path: Path) -> None:
    tasks = """\
    - amazon.aws.rds_instance: >-
        id=db engine=postgres engine_version=16 class=db.t4g.medium allocated_storage=100
        storage_type=gp3 multi_az=yes backup_retention_period=0
    - amazon.aws.ec2_instance:
        instance_type: t3.micro
        detailed_monitoring: 'off'
        volumes: [{device_name: /dev/xvda, ebs: {volume_size: '30', iops: 'many'}}]
    - amazon.aws.cloudwatch_metric_alarm: {name: a, threshold: '0.5', period: "{{ '60' }}"}
    - amazon.aws.ec2_eip: {in_vpc: 1}
    - community.aws.eks_cluster: {name: k, version: 1.35}
"""
    stack = parse(tmp_path, tasks)
    got = values(one(stack, "aws_db_instance"))
    assert (got["allocated_storage"], got["multi_az"]) == (100, True)
    assert (got["engine_version"], got["backup_retention_period"]) == ("16", 0)
    got = values(one(stack, "aws_instance"))
    assert got["monitoring"] is False
    assert got["root_block_device"] == [{"volume_size": 30, "iops": "many"}]
    got = values(one(stack, "aws_cloudwatch_metric_alarm"))
    assert (got["threshold"], got["period"]) == (0.5, 60)
    assert values(one(stack, "aws_eip"))["domain"] == "vpc"
    assert values(one(stack, "aws_eks_cluster"))["version"] == "1.35"


def test_what_is_omitted_inside_a_setting_is_left_out(tmp_path: Path) -> None:
    tasks = """\
    - amazon.aws.ec2_instance:
        instance_type: t3.micro
        volumes:
          - device_name: /dev/xvda
            ebs: {volume_size: 30, iops: '{{ iops | default(omit) }}'}
          - '{{ omit }}'
"""
    got = values(one(parse(tmp_path, tasks), "aws_instance"))
    assert got["root_block_device"] == [{"volume_size": 30}]
    assert "ebs_block_device" not in got
