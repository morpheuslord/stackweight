"""Differences between the code and what runs, on every cloud, and what is not one."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from support.running import SUBSCRIPTION, asset, code, edge, told, write

from stackweight.security import SecurityMap, read_cloudg, security_map

GROUP = "arn:aws:ec2:eu-west-1:123456789012:security-group/sg-1"
ROLE = "arn:aws:iam::123456789012:role/api"


def mapped(
    tmp_path: Path, text: str, rows: list[dict[str, Any]], edges: Any = (), **files: Any
) -> SecurityMap:
    graph = code(tmp_path / "code", text)
    return security_map(graph, read_cloudg(write(tmp_path / "cloud", rows, edges, **files)))


def ingress(ports: tuple[int, int] | None, *sources: str, protocol: str = "tcp") -> dict[str, Any]:
    rule: dict[str, Any] = {"IpProtocol": protocol, "IpRanges": [{"CidrIp": s} for s in sources]}
    return rule if ports is None else {**rule, "FromPort": ports[0], "ToPort": ports[1]}


def firewall(text: str) -> str:
    return f'resource "aws_security_group" "web" {{\n  name = "web"\n{text}}}\n'


CODE_RULE = """  ingress {
    from_port   = 80
    to_port     = 90
    protocol    = "tcp"
    cidr_blocks = ["10.0.0.0/8"]
  }
"""


@pytest.mark.parametrize(
    ("live", "said"),
    [
        ([ingress((80, 90), "10.0.0.0/8")], []),
        # A range of its own, inside the one of the code, but the whole one is gone.
        (
            [ingress((80, 80), "10.1.0.0/16")],
            [
                (
                    "closed",
                    "The code lets 10.0.0.0/8 on ports 80-90 into aws_security_group.web. The "
                    "running one does not.",
                )
            ],
        ),
        (
            [ingress((80, 90), "10.0.0.0/8", "0.0.0.0/0")],
            [
                (
                    "opened",
                    "aws_security_group.web lets in anyone on ports 80-90. No rule in the code "
                    "does.",
                )
            ],
        ),
        (
            [ingress((80, 90), "10.0.0.0/8"), ingress(None, "10.0.0.0/8", protocol="-1")],
            [
                (
                    "opened",
                    "aws_security_group.web lets in 10.0.0.0/8 on every port. No rule in the code "
                    "does.",
                )
            ],
        ),
        (
            [ingress((80, 90), "10.0.0.0/8"), ingress((53, 53), "10.0.0.0/8", protocol="udp")],
            [
                (
                    "opened",
                    "aws_security_group.web lets in 10.0.0.0/8 on port 53 (UDP). No rule in the "
                    "code does.",
                )
            ],
        ),
    ],
)
def test_a_firewall_rule_by_hand(
    tmp_path: Path, live: list[dict[str, Any]], said: list[tuple[str, str]]
) -> None:
    rows = [asset("aws", GROUP, "web", ingress_rules=live)]
    assert told(mapped(tmp_path, firewall(CODE_RULE), rows)) == said


def test_a_rule_that_the_code_leaves_open_is_only_drift_for_the_internet(tmp_path: Path) -> None:
    text = 'variable "office" {}\n' + firewall(CODE_RULE.replace('"10.0.0.0/8"', "var.office"))
    rules = [ingress((80, 90), "198.51.100.0/24"), ingress((22, 22), "0.0.0.0/0")]
    found = mapped(tmp_path, text, [asset("aws", GROUP, "web", ingress_rules=rules)])
    assert [d.running for d in found.differences] == ["anyone on port 22"]


def test_a_policy_by_hand_and_one_the_provider_attached(tmp_path: Path) -> None:
    text = """
resource "aws_iam_role" "api" {
  name = "api"
  assume_role_policy = "{}"
}
resource "aws_iam_role_policy_attachment" "logs" {
  role       = aws_iam_role.api.name
  policy_arn = "arn:aws:iam::aws:policy/CloudWatchLogsFullAccess"
}
"""
    policies = [
        {"PolicyName": "CloudWatchLogsFullAccess"},
        {"PolicyName": "AmazonS3FullAccess"},
    ]
    found = mapped(tmp_path, text, [asset("aws", ROLE, "api", attached_policies=policies)])
    assert told(found) == [
        (
            "changed",
            "aws_iam_role.api has the policy AmazonS3FullAccess, which is not in the code.",
        )
    ]


def test_a_minor_version_is_no_difference_and_a_setting_is(tmp_path: Path) -> None:
    text = """
resource "aws_db_instance" "main" {
  identifier        = "main"
  engine            = "postgres"
  engine_version    = "16"
  instance_class    = "db.t4g.medium"
  allocated_storage = 20
  storage_encrypted = true
}
"""
    row = asset(
        "aws",
        "arn:aws:rds:eu-west-1:123456789012:db:main",
        "main",
        engine_version="16.4",
        instance_class="db.t4g.medium",
        storage_encrypted=False,
    )
    found = mapped(tmp_path, text, [row])
    [difference] = found.differences
    assert (difference.severity, difference.setting) == ("high", "storage_encrypted")
    assert (difference.in_code, difference.running) == ("yes", "no")
    assert difference.message == (
        "aws_db_instance.main runs with storage_encrypted no. The code says yes."
    )


AZURE = """
provider "azurerm" { features {} }
resource "azurerm_network_security_group" "web" {
  name                = "web"
  resource_group_name = "shop"
  security_rule {
    name                       = "https"
    priority                   = 100
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_range     = "443"
    source_address_prefix      = "*"
    destination_address_prefix = "*"
  }
}
resource "azurerm_linux_virtual_machine" "web" {
  name                = "web"
  resource_group_name = "shop"
  size                = "Standard_B2s"
}
resource "azurerm_storage_account" "files" {
  name                            = "shopfiles"
  resource_group_name             = "shop"
  allow_nested_items_to_be_public = false
}
"""


def azure_rule(port: str, source: str, **more: Any) -> dict[str, Any]:
    return {
        "access": "Allow",
        "protocol": "Tcp",
        "source_address_prefixes": [source],
        "destination_port_ranges": [port],
        **more,
    }


def test_azure_firewalls_machines_and_storage(tmp_path: Path) -> None:
    group = f"{SUBSCRIPTION}/Microsoft.Network/networkSecurityGroups/WEB"
    machine = f"{SUBSCRIPTION}/Microsoft.Compute/virtualMachines/web"
    card = f"{SUBSCRIPTION}/Microsoft.Network/networkInterfaces/web-card"
    other = machine.replace("resourceGroups/shop", "resourceGroups/test")
    storage = f"{SUBSCRIPTION}/Microsoft.Storage/storageAccounts/shopfiles"
    vm = "Microsoft.Compute/virtualMachines"
    rows = [
        asset(
            "azure",
            group,
            "WEB",
            resource_type="Microsoft.Network/networkSecurityGroups",
            ingress_rules=[
                azure_rule("443", "*"),
                azure_rule("22", "Internet"),
                azure_rule("*", "VirtualNetwork", default=True),
                azure_rule("8080", "10.0.0.0/8", access="Deny"),
            ],
        ),
        asset("azure", machine, "web", resource_type=vm, vm_size="Standard_B2s"),
        asset("azure", other, "web", resource_type=vm, vm_size="Standard_D8s_v5"),
        asset(
            "azure",
            card,
            "web-card",
            resource_type="Microsoft.Network/networkInterfaces",
            public_ip_ids=["ip"],
        ),
        asset(
            "azure",
            storage,
            "shopfiles",
            resource_type="Microsoft.Storage/storageAccounts",
            public_blob_access=True,
        ),
    ]
    links = [edge(machine, card), edge(card, group, "ATTACHED_TO")]
    found = mapped(tmp_path, AZURE, rows, links)
    web = found.of("azurerm_linux_virtual_machine.web")
    assert web is not None
    assert (web.id, web.internet, web.ports) == (machine, "unknown", None)
    assert web.because == "which network cards it has was not read"
    assert ("opened", "anyone on port 22") in {(d.kind, d.running) for d in found.differences}
    [public] = [d for d in found.differences if d.kind == "changed"]
    assert public.setting == "allow_nested_items_to_be_public"
    assert public.severity == "medium"


GOOGLE = """
provider "google" {
  project = "shop"
  region  = "europe-west1"
}
resource "google_compute_firewall" "web" {
  name          = "web"
  network       = "default"
  source_ranges = ["0.0.0.0/0"]
  allow {
    protocol = "tcp"
    ports    = ["443"]
  }
}
resource "google_storage_bucket" "media" {
  name     = "shop-media"
  location = "EU"
}
"""


def test_google_firewalls_and_buckets(tmp_path: Path) -> None:
    rule = {"action": "allow", "source_ranges": ["0.0.0.0/0"]}
    rows = [
        asset(
            "gcp",
            "//compute.googleapis.com/projects/shop/global/firewalls/web",
            "web",
            region="global",
            account_id="shop",
            gcp_asset_type="compute.googleapis.com/Firewall",
            ingress_rules=[
                {**rule, "protocols": [{"protocol": "tcp", "ports": ["443"]}]},
                {**rule, "protocols": [{"protocol": "tcp", "ports": ["3389"]}]},
                {**rule, "disabled": True, "protocols": [{"protocol": "all"}]},
                {
                    "action": "allow",
                    "source_tags": ["bastion"],
                    "source_service_accounts": ["ci@shop.iam.gserviceaccount.com"],
                    "protocols": [{"protocol": "icmp"}],
                },
            ],
        ),
    ]
    found = mapped(tmp_path, GOOGLE, rows)
    opened = {d.running for d in found.differences if d.kind == "opened"}
    assert opened == {
        "anyone on port 3389",
        "tag bastion on icmp",
        "ci@shop.iam.gserviceaccount.com on icmp",
    }
    missing = [d.message for d in found.differences if d.kind == "missing"]
    assert missing == ["google_storage_bucket.media (shop-media) is in the code and does not run."]


KUBERNETES = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: web, namespace: shop}
spec:
  selector: {matchLabels: {app: web}}
  template:
    metadata: {labels: {app: web}}
    spec: {containers: [{name: web, image: nginx}]}
"""


@pytest.mark.parametrize(("read", "state"), [(True, "running"), (False, "unsure")])
def test_what_runs_in_a_cluster(tmp_path: Path, read: bool, state: str) -> None:
    graph = code(tmp_path / "code", KUBERNETES, "web.yaml")
    row = asset("aws", "k8s://prod/shop/Deployment/web", "web", region="k8s")
    other = asset("aws", "arn:aws:s3:::other", "other")
    steps = {"aws": {"kubernetes:prod" if read else "eks": "SUCCESS"}}
    folder = write(tmp_path / "cloud", [row, other] if read else [other], steps=steps)
    found = security_map(graph, read_cloudg(folder))
    web = next(r for r in found.resources if "deployment" in r.address.lower())
    assert web.state == state, web


DATABASE = """resource "aws_db_instance" "main" {{
  identifier     = "main"
  instance_class = "db.t3.micro"
  {}
}}
"""


@pytest.mark.parametrize(
    ("ignored", "kinds"),
    [
        ("", ["changed"]),
        ("lifecycle { ignore_changes = [instance_class] }", []),
        ("lifecycle { ignore_changes = all }", []),
        ('lifecycle { ignore_changes = [tags["Name"]] }', ["changed"]),
        ("lifecycle { prevent_destroy = true }", ["changed"]),
    ],
)
def test_what_the_code_leaves_alone_is_no_difference(
    tmp_path: Path, ignored: str, kinds: list[str]
) -> None:
    row = asset(
        "aws",
        "arn:aws:rds:eu-west-1:123456789012:db:main",
        "main",
        asset_type="RDS_INSTANCE",
        instance_class="db.m5.large",
    )
    found = mapped(tmp_path, DATABASE.format(ignored), [row])
    assert [d.kind for d in found.differences] == kinds
    assert any("ignore_changes" in g for g in found.gaps) is not bool(kinds)


def test_a_rule_for_anyone_is_told_also_when_the_code_leaves_the_rules_alone(
    tmp_path: Path,
) -> None:
    text = firewall(CODE_RULE + "  lifecycle { ignore_changes = [ingress] }\n")
    live = [ingress((80, 90), "10.0.0.0/8", "0.0.0.0/0"), ingress((22, 22), "10.2.0.0/16")]
    found = mapped(tmp_path, text, [asset("aws", GROUP, "web", ingress_rules=live)])
    assert [d.source for d in found.differences] == ["0.0.0.0/0"]
