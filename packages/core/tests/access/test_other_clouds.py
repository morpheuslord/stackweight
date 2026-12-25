"""Access rules of Azure, Google Cloud, buckets and hosted databases."""

from __future__ import annotations

from pathlib import Path

import pytest
from access.test_access_map import graph_from

from stackweight.access import access_map

AZURE = """
provider "azurerm" { features {} }
resource "azurerm_subnet" "s" { name = "s" }
resource "azurerm_public_ip" "p" { name = "p" }
resource "azurerm_user_assigned_identity" "id" { name = "id" }
resource "azurerm_storage_account" "files" {
  name = "files"
  network_rules {
    default_action = "Deny"
    ip_rules = ["8.8.8.8"]
  }
}
resource "azurerm_mssql_server" "sql" {
  name = "sql"
  public_network_access_enabled = false
}
resource "azurerm_postgresql_flexible_server" "inside" {
  name = "inside"
  delegated_subnet_id = azurerm_subnet.s.id
}
resource "azurerm_postgresql_flexible_server" "outside" { name = "outside" }
resource "azurerm_network_interface" "n" {
  name = "n"
  ip_configuration {
    name = "a"
    subnet_id = azurerm_subnet.s.id
    public_ip_address_id = azurerm_public_ip.p.id
  }
}
resource "azurerm_network_security_group" "nsg" {
  name = "nsg"
  security_rule {
    name = "https"
    direction = "Inbound"
    access = "Allow"
    protocol = "Tcp"
    priority = 100
    source_address_prefix = "Internet"
    source_port_range = "*"
    destination_port_range = "443"
    destination_address_prefix = "*"
  }
}
resource "azurerm_network_security_rule" "ssh" {
  name = "ssh"
  network_security_group_name = azurerm_network_security_group.nsg.name
  direction = "Inbound"
  access = "Allow"
  source_address_prefixes = ["10.0.0.0/8"]
  destination_port_ranges = ["22"]
}
resource "azurerm_subnet_network_security_group_association" "a" {
  subnet_id = azurerm_subnet.s.id
  network_security_group_id = azurerm_network_security_group.nsg.id
}
resource "azurerm_linux_virtual_machine" "vm" {
  name = "vm"
  network_interface_ids = [azurerm_network_interface.n.id]
  identity {
    type = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.id.id]
  }
}
resource "azurerm_role_assignment" "read" {
  scope = azurerm_storage_account.files.id
  role_definition_name = "Storage Blob Data Reader"
  principal_id = azurerm_user_assigned_identity.id.principal_id
}
"""


def test_azure_rules_and_role_assignments(tmp_path: Path) -> None:
    found, _ = access_map(graph_from(tmp_path, AZURE))
    vm = found.reach_of("azurerm_linux_virtual_machine.vm")
    assert vm is not None
    assert vm.level == "internet"
    assert {(o.kind, o.ports) for o in vm.origins} == {("internet", "443"), ("network", "22")}
    levels = {r.address: r.level for r in found.reach}
    assert levels["azurerm_storage_account.files"] == "addresses"
    assert levels["azurerm_mssql_server.sql"] == "network"
    assert levels["azurerm_postgresql_flexible_server.inside"] == "network"
    assert levels["azurerm_postgresql_flexible_server.outside"] == "internet"
    (permission,) = found.permissions
    assert permission.actions == ["Storage Blob Data Reader"]
    assert permission.targets == ["azurerm_storage_account.files"]


GOOGLE = """
provider "google" { region = "asia-south1" }
resource "google_compute_network" "n" { name = "n" }
resource "google_service_account" "app" { account_id = "app" }
resource "google_storage_bucket" "b" {
  name = "b"
  location = "asia-south1"
}
resource "google_compute_firewall" "web" {
  name = "web"
  network = google_compute_network.n.name
  source_ranges = ["0.0.0.0/0"]
  target_tags = ["web"]
  allow {
    protocol = "tcp"
    ports = ["443"]
  }
}
resource "google_compute_firewall" "off" {
  name = "off"
  network = google_compute_network.n.name
  source_ranges = ["0.0.0.0/0"]
  disabled = true
  allow { protocol = "tcp" }
}
resource "google_compute_instance" "web" {
  name = "web"
  machine_type = "e2-medium"
  zone = "asia-south1-a"
  tags = ["web"]
  network_interface {
    network = google_compute_network.n.id
    access_config {}
  }
  service_account {
    email = google_service_account.app.email
    scopes = ["cloud-platform"]
  }
}
resource "google_compute_instance" "job" {
  name = "job"
  machine_type = "e2-medium"
  zone = "asia-south1-a"
  network_interface { network = google_compute_network.n.id }
}
resource "google_storage_bucket_iam_member" "m" {
  bucket = google_storage_bucket.b.name
  role = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.app.email}"
}
resource "google_project_iam_member" "p" {
  project = "p"
  role = "roles/pubsub.publisher"
  member = "serviceAccount:${google_service_account.app.email}"
}
resource "google_cloud_run_v2_service" "open" {
  name = "open"
  location = "asia-south1"
}
resource "google_cloud_run_v2_service" "inner" {
  name = "inner"
  location = "asia-south1"
  ingress = "INGRESS_TRAFFIC_INTERNAL_ONLY"
}
resource "google_sql_database_instance" "db" {
  name = "db"
  settings {
    tier = "db-f1-micro"
    ip_configuration {
      ipv4_enabled = true
      authorized_networks { value = "0.0.0.0/0" }
    }
  }
}
"""


def test_google_cloud_rules_and_members(tmp_path: Path) -> None:
    found, _ = access_map(graph_from(tmp_path, GOOGLE))
    assert {r.address: r.level for r in found.reach} == {
        "google_compute_instance.web": "internet",
        "google_compute_instance.job": "closed",
        "google_cloud_run_v2_service.open": "internet",
        "google_cloud_run_v2_service.inner": "network",
        "google_sql_database_instance.db": "internet",
    }
    held = {p.policy: p for p in found.permissions}
    assert held["google_storage_bucket_iam_member.m"].targets == ["google_storage_bucket.b"]
    assert held["google_project_iam_member.p"].resource == "*"
    assert [f.address for f in found.findings if f.code == "database_open"] == [
        "google_sql_database_instance.db"
    ]


BUCKET = """
provider "aws" {{ region = "ap-south-1" }}
resource "aws_s3_bucket" "b" {{ bucket = "b" }}
data "aws_iam_policy_document" "d" {{
  statement {{
    actions = ["s3:GetObject"]
    resources = ["${{aws_s3_bucket.b.arn}}/*"]
    principals {{
      type = "{kind}"
      identifiers = ["{who}"]
    }}
  }}
}}
resource "aws_cloudfront_origin_access_identity" "o" {{ comment = "b" }}
resource "aws_s3_bucket_policy" "p" {{
  bucket = aws_s3_bucket.b.id
  policy = {policy}
}}
{block}
"""
BLOCK = """
resource "aws_s3_bucket_public_access_block" "x" {
  bucket = aws_s3_bucket.b.id
  block_public_policy = true
  restrict_public_buckets = true
}
"""
DOCUMENT = "data.aws_iam_policy_document.d.json"
JSON = (
    'jsonencode({Statement = [{Effect = "Allow", Action = "s3:GetObject", '
    'Principal = WHO, Resource = "${aws_s3_bucket.b.arn}/*"}]})'
)


@pytest.mark.parametrize(
    ("kind", "who", "policy", "block", "level"),
    [
        ("AWS", "*", DOCUMENT, "", "internet"),
        ("AWS", "*", DOCUMENT, BLOCK, "closed"),
        ("Service", "cloudfront.amazonaws.com", DOCUMENT, "", "cloudfront"),
        ("AWS", "x", JSON.replace("WHO", '"*"'), "", "internet"),
        (
            *("AWS", "x"),
            JSON.replace("WHO", '{ Service = "cloudfront.amazonaws.com" }'),
            *("", "cloudfront"),
        ),
        # An access identity, by its name and by reference.
        (
            *("AWS", "x"),
            JSON.replace(
                "WHO",
                '{ AWS = "arn:aws:iam::cloudfront:user/CloudFront Origin Access Identity E2QWR" }',
            ),
            *("", "cloudfront"),
        ),
        ("AWS", "${aws_cloudfront_origin_access_identity.o.iam_arn}", DOCUMENT, "", "cloudfront"),
        # Names that only contain the word are someone else.
        (
            *("AWS", "x"),
            JSON.replace("WHO", '{ AWS = "arn:aws:iam::123456789012:role/cloudfront-logs" }'),
            *("", "closed"),
        ),
        (
            *("AWS", "x"),
            JSON.replace("WHO", '{ Service = "cloudfront.amazonaws.com.example.org" }'),
            *("", "closed"),
        ),
        ("Service", "logs.cloudfront.amazonaws.com", DOCUMENT, "", "closed"),
        # A statement that denies lets nobody in.
        (
            *("AWS", "x"),
            JSON.replace("WHO", '"*"').replace('"Allow"', '"Deny"'),
            *("", "closed"),
        ),
    ],
)
def test_a_bucket_is_private_until_a_policy_opens_it(
    tmp_path: Path, kind: str, who: str, policy: str, block: str, level: str
) -> None:
    text = BUCKET.format(kind=kind, who=who, policy=policy, block=block)
    reach = access_map(graph_from(tmp_path, text))[0].reach_of("aws_s3_bucket.b")
    assert reach is not None
    assert reach.level == level


DATABASES = """
resource "supabase_project" "a" {
  name = "a"
  region = "ap-south-1"
}
resource "supabase_project" "b" {
  name = "b"
  region = "ap-south-1"
}
resource "supabase_settings" "b" {
  project_ref = supabase_project.b.id
  network = jsonencode({ restrictions = ["8.8.8.8/32"] })
}
resource "neon_project" "n" { allowed_ips = ["9.9.9.9"] }
resource "mongodbatlas_advanced_cluster" "c" { name = "c" }
resource "mongodbatlas_project_ip_access_list" "l" { cidr_block = "0.0.0.0/0" }
resource "cloudflare_r2_bucket" "r" {
  account_id = "a"
  name = "r"
}
resource "cloudflare_workers_script" "w" {
  account_id = "a"
  script_name = "w"
  bindings = [{
    name = "MEDIA"
    type = "r2_bucket"
    bucket_name = cloudflare_r2_bucket.r.name
  }]
}
"""


def test_hosted_databases_are_open_until_an_allow_list_closes_them(tmp_path: Path) -> None:
    found, _ = access_map(graph_from(tmp_path, DATABASES))
    levels = {r.address: r.level for r in found.reach}
    assert levels == {
        "supabase_project.a": "internet",
        "supabase_project.b": "addresses",
        "neon_project.n": "addresses",
        "mongodbatlas_advanced_cluster.c": "internet",
    }
    assert {f.address for f in found.findings if f.code == "database_open"} == {
        "supabase_project.a",
        "mongodbatlas_advanced_cluster.c",
    }
    (binding,) = found.permissions
    assert (binding.holder, binding.targets) == (
        "cloudflare_workers_script.w",
        ["cloudflare_r2_bucket.r"],
    )
