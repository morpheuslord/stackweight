"""Outside services found in settings, and the gateways traffic leaves through."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.platform_prices import catalog

from stackweight.graph.build import StackGraph, build_graph
from stackweight.graph.outside import known_service
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack


def _graph(tmp_path: Path, text: str) -> StackGraph:
    (tmp_path / "main.tf").write_text(text, encoding="utf-8")
    return build_graph(parse_stack(tmp_path, ParseOptions()), catalog())


def _function(variables: str) -> str:
    return f"""
resource "aws_lambda_function" "fn" {{
  function_name = "fn"
  environment {{
    variables = {{ {variables} }}
  }}
}}
"""


@pytest.mark.parametrize(
    ("variable", "host", "kind", "service"),
    [
        ('A = "https://api.stripe.com/v1"', "api.stripe.com", "api", "Stripe"),
        (
            'A = "postgresql://u:p%40ss@db.abc.supabase.co:5432/x"',
            "db.abc.supabase.co",
            "database",
            "Supabase",
        ),
        ('A = "mongodb+srv://u:p@c0.ab1.mongodb.net/x"', "c0.ab1.mongodb.net", "database", None),
        ('A = "rediss://:pw@eu1.upstash.io:6379"', "eu1.upstash.io", "cache", "Upstash"),
        ('SMTP_HOST = "mail.vendor.io"', "mail.vendor.io", "api", None),
        ('SMTP_HOST = "mail.vendor.io:587"', "mail.vendor.io", "api", None),
        (
            'WAREHOUSE_URL = "ab123.eu-west-1.snowflakecomputing.com"',
            "ab123.eu-west-1.snowflakecomputing.com",
            "warehouse",
            "Snowflake",
        ),
    ],
)
def test_a_host_in_a_setting_becomes_a_service(
    tmp_path: Path, variable: str, host: str, kind: str, service: str | None
) -> None:
    graph = _graph(tmp_path, _function(variable))
    node = graph.resources[f"outside.{host}"]
    assert node.attributes["kind"].value == kind
    if service is not None:
        assert node.name == service
    assert ("aws_lambda_function.fn", node.address) in {
        (e.source, e.target) for e in graph.edges if e.attribute == "settings"
    }


@pytest.mark.parametrize(
    "variable",
    [
        'A = "https://db.internal/x"',
        'A = "https://sqs.ap-south-1.amazonaws.com/1/q"',
        'A = "https://example.com"',
        'LOG_LEVEL = "info.debug"',
        'VERSION = "1.2.3"',
        'A = "http://10.0.0.1/x"',
    ],
)
def test_the_stacks_own_and_cloud_hosts_are_left_out(tmp_path: Path, variable: str) -> None:
    graph = _graph(tmp_path, _function(variable))
    assert [a for a in graph.resources if a.startswith("outside.")] == []


def test_only_the_host_is_kept(tmp_path: Path) -> None:
    graph = _graph(
        tmp_path, _function('A = "postgres://admin:hunter2@db.vendor.io:5432/prod?key=abc"')
    )
    node = graph.resources["outside.db.vendor.io"].model_dump_json()
    assert not any(secret in node for secret in ("admin", "hunter2", "prod", "abc"))


def test_a_task_definitions_settings_belong_to_the_service_that_runs_it(tmp_path: Path) -> None:
    graph = _graph(
        tmp_path,
        """
resource "aws_ecs_task_definition" "web" {
  family = "web"
  container_definitions = jsonencode([{
    name = "web"
    environment = [{ name = "SEARCH_URL", value = "https://x.algolia.net" }]
  }])
}
resource "aws_ecs_service" "web" {
  name            = "web"
  task_definition = aws_ecs_task_definition.web.arn
}
""",
    )
    calls = [(e.source, e.target) for e in graph.edges if e.attribute == "settings"]
    assert calls == [("aws_ecs_service.web", "outside.x.algolia.net")]


def test_a_project_variable_belongs_to_its_project(tmp_path: Path) -> None:
    graph = _graph(
        tmp_path,
        """
resource "vercel_project" "web" { name = "web" }
resource "vercel_project_environment_variable" "db" {
  project_id = vercel_project.web.id
  key        = "DATABASE_URL"
  value      = "postgres://u:p@ep-x.ap-south-1.aws.neon.tech/db"
}
""",
    )
    calls = [(e.source, e.target) for e in graph.edges if e.attribute == "settings"]
    assert calls == [("vercel_project.web", "outside.ep-x.ap-south-1.aws.neon.tech")]


def test_an_unknown_host_has_no_service_name() -> None:
    assert known_service("vendor.io") is None
    assert known_service("notstripe.com") is None


NETWORK = """
resource "aws_vpc" "v" { cidr_block = "10.0.0.0/16" }
resource "aws_subnet" "public" {
  vpc_id = aws_vpc.v.id
  availability_zone = "ap-south-1a"
}
resource "aws_subnet" "private" {
  vpc_id = aws_vpc.v.id
  availability_zone = "ap-south-1b"
}
resource "aws_nat_gateway" "nat" { subnet_id = aws_subnet.public.id }
resource "aws_route_table" "private" { vpc_id = aws_vpc.v.id }
resource "aws_route" "out" {
  route_table_id         = aws_route_table.private.id
  destination_cidr_block = "0.0.0.0/0"
  nat_gateway_id         = aws_nat_gateway.nat.id
}
resource "aws_route_table_association" "private" {
  subnet_id      = aws_subnet.private.id
  route_table_id = aws_route_table.private.id
}
resource "aws_instance" "web" { subnet_id = aws_subnet.public.id }
resource "aws_instance" "api" { subnet_id = aws_subnet.private.id }
resource "aws_lambda_function" "fn" {
  function_name = "fn"
  vpc_config {
    subnet_ids         = [aws_subnet.private.id]
    security_group_ids = []
  }
}
resource "aws_lambda_function" "outside_vpc" { function_name = "x" }
resource "aws_db_subnet_group" "db" { subnet_ids = [aws_subnet.private.id] }
"""


def test_the_gateway_comes_from_the_subnets_route(tmp_path: Path) -> None:
    graph = _graph(tmp_path, NETWORK)
    assert graph.gateways == {
        "aws_instance.api": ["aws_nat_gateway.nat"],
        "aws_lambda_function.fn": ["aws_nat_gateway.nat"],
    }


def test_azure_and_google_gateways(tmp_path: Path) -> None:
    graph = _graph(
        tmp_path,
        """
resource "azurerm_subnet" "app" { name = "app" }
resource "azurerm_nat_gateway" "nat" { name = "nat" }
resource "azurerm_subnet_nat_gateway_association" "app" {
  subnet_id      = azurerm_subnet.app.id
  nat_gateway_id = azurerm_nat_gateway.nat.id
}
resource "azurerm_network_interface" "vm" {
  ip_configuration { subnet_id = azurerm_subnet.app.id }
}
resource "azurerm_linux_virtual_machine" "vm" {
  network_interface_ids = [azurerm_network_interface.vm.id]
}
resource "google_compute_router_nat" "nat" { name = "nat" }
resource "google_compute_instance" "private" {
  network_interface { network = "default" }
}
resource "google_compute_instance" "public" {
  network_interface {
    network = "default"
    access_config {}
  }
}
""",
    )
    assert graph.gateways["azurerm_linux_virtual_machine.vm"] == ["azurerm_nat_gateway.nat"]
    assert graph.gateways["google_compute_instance.private"] == ["google_compute_router_nat.nat"]
    assert "google_compute_instance.public" not in graph.gateways


def test_an_ansible_function_calls_outside_services_like_a_terraform_one() -> None:
    stack = Path(__file__).parents[1] / "fixtures" / "stacks" / "ansible" / "outside_calls"
    graph = build_graph(parse_stack(stack, ParseOptions()), catalog())
    function = next(r for r in graph.resources.values() if r.type == "aws_lambda_function")
    assert function.placement.subnet_id.value == "ansible.site.subnet.aws_subnet"
    called = {e.target for e in graph.edges if e.source == function.address}
    outside = sorted(address for address in called if address.startswith("outside."))
    assert outside == ["outside.api.stripe.com", "outside.db.example.supabase.co"]
