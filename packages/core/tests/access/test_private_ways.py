"""Twingate, Tailscale and Cloudflare tunnels: who gets in through them, and to what."""

from __future__ import annotations

from pathlib import Path

import pytest
from access.test_access_map import graph_from
from typer.testing import CliRunner

from stackweight.access import PrivateWay, access_map
from stackweight.cli.app import app
from stackweight.private_access import client_of_chart, client_of_image, clients_in_script

NETWORK = """
provider "aws" { region = "eu-central-1" }
resource "aws_vpc" "main" { cidr_block = "10.0.0.0/16" }
resource "aws_subnet" "a" {
  vpc_id     = aws_vpc.main.id
  cidr_block = "10.0.1.0/24"
}
resource "aws_instance" "app" {
  instance_type = "t3.small"
  subnet_id     = aws_subnet.a.id
}
"""
TWINGATE = """
resource "aws_instance" "connector" {
  instance_type = "t3.micro"
  user_data     = "curl https://binaries.twingate.com/connector/setup.sh | bash"
}
resource "twingate_remote_network" "n" { name = "aws" }
resource "twingate_group" "dev" { name = "Developers" }
resource "twingate_service_account" "ci" { name = "CI" }
resource "twingate_resource" "app" {
  name              = "app"
  address           = aws_instance.app.private_ip
  remote_network_id = twingate_remote_network.n.id
  protocols = {
    tcp = { policy = "RESTRICTED", ports = ["22", "443"] }
    udp = { policy = "DENY_ALL" }
  }
  dynamic "access_group" {
    for_each = toset([twingate_group.dev.id])
    content { group_id = access_group.value }
  }
}
resource "twingate_resource" "net" {
  name              = "net"
  address           = "10.0.1.0/24"
  remote_network_id = twingate_remote_network.n.id
}
resource "twingate_resource" "off" {
  name              = "off"
  address           = "10.0.9.0/24"
  is_active         = false
  remote_network_id = twingate_remote_network.n.id
}
resource "twingate_resource_access" "net" {
  resource_id = twingate_resource.net.id
  group_id    = twingate_group.dev.id
}
"""
TAILSCALE = """
resource "tailscale_acl" "main" {
  acl = <<-EOT
  {
    // the people on call
    "groups": { "group:ops": ["ana@example.com", "bo@example.com"], },
    "hosts": { "app": "10.0.1.7" },
    "acls": [
      {"action": "accept", "src": ["group:ops"], "dst": ["10.0.0.0/16:22"]},
      {"action": "accept", "src": ["*"], "dst": ["app:443"]}, /* everyone */
    ],
  }
  EOT
}
resource "tailscale_device_subnet_routes" "router" {
  device_id = "1"
  routes    = [aws_vpc.main.cidr_block]
}
"""
TUNNEL = """
resource "aws_ecs_task_definition" "tunnel" {
  family                = "tunnel"
  container_definitions = jsonencode([{ name = "t", image = "cloudflare/cloudflared:2026.1.0" }])
}
resource "aws_ecs_service" "tunnel" {
  name            = "tunnel"
  task_definition = aws_ecs_task_definition.tunnel.arn
}
resource "cloudflare_zero_trust_tunnel_cloudflared" "t" { name = "t" }
resource "cloudflare_zero_trust_access_application" "admin" {
  name   = "Admin"
  domain = "admin.example.com"
}
resource "cloudflare_zero_trust_tunnel_cloudflared_config" "t" {
  tunnel_id = cloudflare_zero_trust_tunnel_cloudflared.t.id
  config = {
    ingress = [
      { hostname = "admin.example.com", service = "http://${aws_instance.app.private_ip}:8080" },
      { hostname = "www.example.com", service = "http://localhost:80" },
      { service = "http_status:404" },
    ]
  }
}
"""


def _ways(tmp_path: Path, code: str) -> dict[str, PrivateWay]:
    found, _ = access_map(graph_from(tmp_path, NETWORK + code))
    return {f"{w.address} {w.reaches} {w.ports}": w for w in found.private}


def test_twingate_groups_and_what_they_reach(tmp_path: Path) -> None:
    ways = _ways(tmp_path, TWINGATE)
    assert len(ways) == 2  # the inactive resource lets nobody in
    app = ways["twingate_resource.app None tcp 22, tcp 443"]
    assert (app.who, app.targets) == (["Developers"], ["aws_instance.app"])
    assert app.runs_on == ["aws_instance.connector"]
    net = ways["twingate_resource.net 10.0.1.0/24 all"]
    assert (net.who, net.targets) == (["Developers"], ["aws_vpc.main", "aws_subnet.a"])


def test_the_tailnet_policy_says_who(tmp_path: Path) -> None:
    ways = _ways(tmp_path, TAILSCALE)
    route = ways["tailscale_device_subnet_routes.router 10.0.0.0/16 all"]
    assert route.who == ["group:ops", "*"] or route.who == ["group:ops"]
    assert route.targets == ["aws_vpc.main", "aws_subnet.a"]
    assert ways["tailscale_acl.main 10.0.0.0/16 22"].who == ["group:ops"]
    everyone = ways["tailscale_acl.main 10.0.1.7 443"]
    assert everyone.who == ["everyone in the tailnet"]
    assert everyone.targets == ["aws_vpc.main", "aws_subnet.a"]


def test_a_tunnel_leads_to_the_service_behind_it(tmp_path: Path) -> None:
    ways = list(_ways(tmp_path, TUNNEL).values())
    admin, www = ways
    assert (admin.who, admin.targets) == (["Admin"], ["aws_instance.app"])
    assert www.who == ["anyone on the internet"]
    assert admin.runs_on == ["aws_ecs_service.tunnel"]


def test_a_client_alone_is_told(tmp_path: Path) -> None:
    code = """
resource "aws_instance" "vpn" {
  instance_type = "t3.micro"
  user_data     = "curl -fsSL https://tailscale.com/install.sh | sh"
}
"""
    (way,) = _ways(tmp_path, code).values()
    assert (way.service, way.address, way.who) == ("tailscale", "aws_instance.vpn", [])
    assert "Tailscale client" in str(way.note)


def test_the_command_lists_the_private_ways(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(NETWORK + TWINGATE, encoding="utf-8")
    text = CliRunner().invoke(app, ["access", str(tmp_path)]).stdout
    assert "Ways in that are not open to the internet:" in text
    assert "aws_instance.app on tcp 22, tcp 443" in text
    assert "runs on Twingate: aws_instance.connector" in text


@pytest.mark.parametrize(
    ("image", "client"),
    [
        ("twingate/connector:1", "twingate"),
        ("ghcr.io/tailscale/tailscale", "tailscale"),
        ("docker.io/cloudflare/cloudflared@sha256:0", "cloudflare"),
        ("example/twingate-docs", None),
        ("cloudflare/python-worker", None),
    ],
)
def test_the_image_tells_the_client(image: str, client: str | None) -> None:
    assert client_of_image(image) == client


def test_charts_and_scripts_tell_the_client() -> None:
    assert client_of_chart({"chart": "tailscale-operator"}) == "tailscale"
    chart = {"chart": "connector", "repository": "https://twingate.github.io/helm-charts"}
    assert client_of_chart(chart) == "twingate"
    assert client_of_chart({"chart": "cloudflare-tunnel"}) == "cloudflare"
    assert client_of_chart({"chart": "redis"}) is None
    script = "apt-get install -y cloudflared\ntailscale up"
    assert clients_in_script(script) == ["tailscale", "cloudflare"]
    assert clients_in_script("echo hello") == []
