"""Which way calls leave a private network, and what they pass, read from the network's code."""

from __future__ import annotations

import json
from collections import Counter
from datetime import date
from pathlib import Path

import pytest
from support.platform_prices import catalog, price_source

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.graph.build import build_graph
from stackweight.load.definitions import compile_definitions
from stackweight.load.division import load_figures
from stackweight.load.drivers import LoadInputs, action_rates, resolve_drivers
from stackweight.load.operations import Dimension
from stackweight.load.routing import Router, RoutingResult
from stackweight.load.trace import TraceStore
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.fetchers import PriceRow
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario

NAT = "aws_nat_gateway.nat"
API = "aws_instance.api"
PRICES = Path(__file__).parents[1] / "realism" / "prices" / "aws.jsonl"

NETWORK = """
provider "aws" { region = "us-east-1" }
provider "aws" {
  alias  = "far"
  region = "eu-west-1"
}
resource "aws_vpc" "net" { cidr_block = "10.0.0.0/16" }
resource "aws_subnet" "public" {
  vpc_id            = aws_vpc.net.id
  availability_zone = "us-east-1%(nat_zone)s"
}
resource "aws_nat_gateway" "nat" { subnet_id = aws_subnet.public.id }
resource "aws_subnet" "app" {
  vpc_id            = aws_vpc.net.id
  availability_zone = "us-east-1a"
}
resource "aws_route_table" "app" {
  vpc_id = aws_vpc.net.id
  %(route)s
}
resource "aws_route_table_association" "app" {
  subnet_id      = aws_subnet.app.id
  route_table_id = aws_route_table.app.id
}
resource "aws_instance" "api" {
  instance_type = "m6i.large"
  subnet_id     = aws_subnet.app.id
}
resource "aws_s3_bucket" "files" { bucket = "files" }
resource "aws_s3_bucket" "copy" {
  provider = aws.far
  bucket   = "copy"
}
resource "aws_dynamodb_table" "items" { name = "items" }
resource "aws_sqs_queue" "jobs" { name = "jobs" }
"""
TO_NAT = 'route {\n cidr_block = "0.0.0.0/0"\n nat_gateway_id = aws_nat_gateway.nat.id\n }'


def _network(nat_zone: str = "a", route: str = TO_NAT, more: str = "") -> str:
    return NETWORK % {"nat_zone": nat_zone, "route": route} + more


def _endpoint(service: str, rest: str) -> str:
    return (
        f'resource "aws_vpc_endpoint" "{service}" {{\n  vpc_id = aws_vpc.net.id\n'
        f'  service_name = "com.amazonaws.us-east-1.{service}"\n  {rest}\n}}\n'
    )


def _load(at: str, to: str, do: str = "object_get", via: str = "") -> str:
    return f"""
version: 1
drivers: {{r: {{kind: rate, value: 50, every: second}}}}
actions:
  read:
    rate: drivers.r
    request:
      at: "{at}"
      steps:
        - {{do: {do}, to: "{to}", send: 1000, receive: 40000{via}}}
"""


def _route(tmp_path: Path, text: str, load: str) -> RoutingResult:
    (tmp_path / "main.tf").write_text(text, encoding="utf-8")
    graph = build_graph(parse_stack(tmp_path, ParseOptions()), catalog())
    defs, trace = compile_definitions(load), TraceStore()
    rates = action_rates(defs, resolve_drivers(defs, LoadInputs(), trace), trace)
    return Router().route(defs, rates, graph, frozenset(), 3, trace)


def _legs(result: RoutingResult) -> Counter[tuple[str, str, str | None]]:
    """The bytes a second of every flow between resources."""
    out: Counter[tuple[str, str, str | None]] = Counter()
    for flow in result.flows:
        if "internet" not in (flow.source, flow.target):
            out[flow.source, flow.target, flow.via] += round(flow.bytes_per_month / 2_628_000)
    return out


def _said(result: RoutingResult) -> list[str]:
    return [d.message for d in result.diagnostics if d.path.startswith("network.")]


@pytest.mark.parametrize(
    ("target", "do"),
    [
        ("aws_s3_bucket.files", "object_get"),
        ("aws_s3_bucket.copy", "object_get"),
        ("aws_dynamodb_table.items", "db_read"),
        ("aws_sqs_queue.jobs", "queue_message"),
    ],
)
def test_a_service_outside_the_network_is_reached_through_the_route(
    tmp_path: Path, target: str, do: str
) -> None:
    result = _route(tmp_path, _network(), _load(API, target, do))
    assert _legs(result) == {(API, target, NAT): 50_000, (target, API, NAT): 2_000_000}
    assert result.demand[NAT, Dimension.NETWORK_BPS].per_s_avg == pytest.approx(2_050_000)
    assert _said(result) == []


def test_the_gateway_is_on_the_bill(tmp_path: Path) -> None:
    """50 reads of 40 KB a second: 4,895 GB a month at 4.5 cents, which used to be missing."""
    (tmp_path / "main.tf").write_text(_network(), encoding="utf-8")
    listed = PRICES.read_text(encoding="utf-8").splitlines()[1:]
    since = {"effective_from": date(2026, 12, 25), "provider": "aws"}
    rows = [PriceRow.model_validate(since | json.loads(x)) for x in listed if "NatGateway" in x]
    evaluator = Evaluator(catalog(), price_source(tmp_path, rows), LibraryBenchmarks.load_builtin())
    load = compile_definitions(_load(API, "aws_s3_bucket.files").replace("1000,", "0,"))
    result = evaluator.evaluate(
        parse_stack(tmp_path, ParseOptions()), Scenario(name="b", is_baseline=True), load
    )
    (line,) = [i for i in result.estimate.line_items if i.flow and i.flow.via == NAT]
    assert float(line.monthly_usd or 0) == pytest.approx(50 * 40_000 * 2_628_000 / 1024**3 * 0.045)


@pytest.mark.parametrize(
    ("service", "target", "do"),
    [
        ("s3", "aws_s3_bucket.files", "object_get"),
        ("dynamodb", "aws_dynamodb_table.items", "db_read"),
    ],
)
def test_a_gateway_endpoint_is_free(tmp_path: Path, service: str, target: str, do: str) -> None:
    more = _endpoint(service, "route_table_ids = [aws_route_table.app.id]")
    result = _route(tmp_path, _network(more=more), _load(API, target, do))
    assert {via for _, _, via in _legs(result)} == {None}
    assert (NAT, Dimension.NETWORK_BPS) not in result.demand
    assert _said(result) == []


def test_a_gateway_endpoint_serves_its_own_region_and_tables(tmp_path: Path) -> None:
    joined = """
resource "aws_vpc_endpoint_route_table_association" "s3" {
  vpc_endpoint_id = aws_vpc_endpoint.s3.id
  route_table_id  = aws_route_table.app.id
}
"""
    text = _network(more=_endpoint("s3", "") + joined)
    near = _route(tmp_path, text, _load(API, "aws_s3_bucket.files"))
    assert {via for _, _, via in _legs(near)} == {None}
    far = _route(tmp_path, text, _load(API, "aws_s3_bucket.copy"))
    assert {via for _, _, via in _legs(far)} == {NAT}
    other = _network(more=_endpoint("s3", ""))  # in no route table
    result = _route(tmp_path, other, _load(API, "aws_s3_bucket.files"))
    assert {via for _, _, via in _legs(result)} == {NAT}


def test_an_interface_endpoint_takes_the_traffic_at_its_own_price(tmp_path: Path) -> None:
    rest = 'vpc_endpoint_type = "Interface"\n  subnet_ids = [aws_subnet.app.id]\n  '
    load = _load(API, "aws_sqs_queue.jobs", "queue_message")
    result = _route(
        tmp_path, _network("b", more=_endpoint("sqs", rest + "private_dns_enabled = true")), load
    )
    assert {via for _, _, via in _legs(result)} == {"aws_vpc_endpoint.sqs"}
    moved = result.demand["aws_vpc_endpoint.sqs", Dimension.NETWORK_BPS].per_s_avg
    assert moved == pytest.approx(2_050_000)
    assert (NAT, Dimension.NETWORK_BPS) not in result.demand
    # Without private DNS, a program that uses the usual name still goes through the gateway.
    result = _route(tmp_path, _network(more=_endpoint("sqs", rest)), load)
    assert {via for _, _, via in _legs(result)} == {NAT}
    (said,) = _said(result)
    assert "private DNS" in said
    assert "counted through the NAT gateway" in said


@pytest.mark.parametrize(
    ("route", "reason"),
    [
        ("", "has no way out that can be read"),
        ('route {\n cidr_block = "0.0.0.0/0"\n transit_gateway_id = "tgw-1"\n }', "no way out"),
    ],
)
def test_a_way_that_cannot_be_read_is_said(tmp_path: Path, route: str, reason: str) -> None:
    result = _route(tmp_path, _network(route=route), _load(API, "aws_s3_bucket.files"))
    assert {via for _, _, via in _legs(result)} == {None}
    (said,) = _said(result)
    assert reason in said
    assert "not counted here; name the way with via" in said


def test_a_subnet_that_is_not_in_the_code_is_said(tmp_path: Path) -> None:
    text = """
provider "aws" { region = "us-east-1" }
variable "subnet" { type = string }
resource "aws_instance" "api" {
  instance_type = "m6i.large"
  subnet_id     = var.subnet
  %s
}
resource "aws_s3_bucket" "files" { bucket = "files" }
"""
    load = _load(API, "aws_s3_bucket.files")
    (said,) = _said(_route(tmp_path, text % "", load))
    assert "its subnet is not in the code" in said
    assert _said(_route(tmp_path, text % "associate_public_ip_address = true", load)) == []


def test_a_public_subnet_needs_no_gateway(tmp_path: Path) -> None:
    text = _network(
        route='route {\n cidr_block = "0.0.0.0/0"\n gateway_id = aws_internet_gateway.out.id\n }',
        more='resource "aws_internet_gateway" "out" { vpc_id = aws_vpc.net.id }\n',
    )
    result = _route(tmp_path, text, _load(API, "aws_s3_bucket.files"))
    assert {via for _, _, via in _legs(result)} == {None}
    assert _said(result) == []


@pytest.mark.parametrize("via", ["", ", via: aws_nat_gateway.nat"])
def test_a_gateway_in_another_zone_is_paid_for_both_ways(tmp_path: Path, via: str) -> None:
    load = _load(API, "aws_s3_bucket.files", via=via)
    legs = _legs(_route(tmp_path, _network("b"), load))
    assert legs[API, NAT, None] == 50_000
    assert legs[NAT, API, None] == 2_000_000
    same = _legs(_route(tmp_path, _network("a"), load))
    assert NAT not in {end for source, target, _ in same for end in (source, target)}


def test_a_gateway_in_each_zone_keeps_the_traffic_there(tmp_path: Path) -> None:
    zone = """
resource "aws_subnet" "public_{z}" {{
  vpc_id            = aws_vpc.net.id
  availability_zone = "us-east-1{z}"
}}
resource "aws_nat_gateway" "{z}" {{ subnet_id = aws_subnet.public_{z}.id }}
resource "aws_subnet" "{z}" {{
  vpc_id            = aws_vpc.net.id
  availability_zone = "us-east-1{z}"
}}
resource "aws_route_table" "{z}" {{
  vpc_id = aws_vpc.net.id
  route {{
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.{z}.id
  }}
}}
resource "aws_route_table_association" "{z}" {{
  subnet_id      = aws_subnet.{z}.id
  route_table_id = aws_route_table.{z}.id
}}
"""
    group = """
resource "aws_vpc" "net" { cidr_block = "10.0.0.0/16" }
resource "aws_launch_template" "web" { instance_type = "m6i.large" }
resource "aws_autoscaling_group" "web" {
  desired_capacity    = 4
  min_size            = 4
  max_size            = 4
  vpc_zone_identifier = [aws_subnet.a.id, aws_subnet.b.id]
  launch_template { id = aws_launch_template.web.id }
}
resource "aws_s3_bucket" "files" { bucket = "files" }
"""
    text = 'provider "aws" { region = "us-east-1" }\n' + group
    text += zone.format(z="a") + zone.format(z="b")
    load = _load("aws_autoscaling_group.web", "aws_s3_bucket.files")
    legs = _legs(_route(tmp_path, text, load))
    assert {v for _, _, v in legs} == {"aws_nat_gateway.a", "aws_nat_gateway.b"}
    assert sum(legs.values()) == 2_050_000


AZURE = """
provider "azurerm" { features {} }
resource "azurerm_resource_group" "rg" {
  name     = "rg"
  location = "westeurope"
}
resource "azurerm_subnet" "app" {
  name = "app"
  %s
}
resource "azurerm_nat_gateway" "nat" {
  name     = "nat"
  location = "westeurope"
}
resource "azurerm_subnet_nat_gateway_association" "app" {
  subnet_id      = azurerm_subnet.app.id
  nat_gateway_id = azurerm_nat_gateway.nat.id
}
resource "azurerm_network_interface" "vm" {
  location = "westeurope"
  ip_configuration { subnet_id = azurerm_subnet.app.id }
}
resource "azurerm_linux_virtual_machine" "vm" {
  location              = "westeurope"
  size                  = "Standard_D2s_v5"
  network_interface_ids = [azurerm_network_interface.vm.id]
}
resource "azurerm_storage_account" "files" {
  name                     = "files"
  location                 = "westeurope"
  account_tier             = "Standard"
  account_replication_type = "LRS"
}
"""
VM = "azurerm_linux_virtual_machine.vm"
STORE = "azurerm_storage_account.files"


def test_azure_takes_the_nat_gateway_of_the_subnet(tmp_path: Path) -> None:
    gateway = "azurerm_nat_gateway.nat"
    result = _route(tmp_path, AZURE % "", _load(VM, STORE))
    legs = _legs(result)
    assert legs[VM, STORE, gateway] == 50_000
    assert legs[STORE, VM, gateway] == 2_000_000
    assert result.demand[gateway, Dimension.NETWORK_BPS].per_s_avg == pytest.approx(2_050_000)
    assert _said(result) == []


def test_an_azure_service_endpoint_is_free(tmp_path: Path) -> None:
    text = AZURE % 'service_endpoints = ["Microsoft.Storage"]'
    result = _route(tmp_path, text, _load(VM, STORE))
    assert {via for _, _, via in _legs(result)} == {None}
    other = _route(tmp_path, AZURE % 'service_endpoints = ["Microsoft.Sql"]', _load(VM, STORE))
    assert "azurerm_nat_gateway.nat" in {via for _, _, via in _legs(other)}


def test_an_azure_private_endpoint_has_its_own_price(tmp_path: Path) -> None:
    more = """
resource "azurerm_private_endpoint" "files" {
  name      = "files"
  location  = "westeurope"
  subnet_id = azurerm_subnet.app.id
  private_service_connection {
    name                           = "files"
    is_manual_connection           = false
    private_connection_resource_id = azurerm_storage_account.files.id
    subresource_names              = ["blob"]
  }
}
"""
    result = _route(tmp_path, AZURE % "" + more, _load(VM, STORE))
    assert {via for _, _, via in _legs(result)} == {"azurerm_private_endpoint.files"}
    assert ("azurerm_nat_gateway.nat", Dimension.NETWORK_BPS) not in result.demand
    figures = load_figures(result)["azurerm_private_endpoint.files"]
    assert figures["received_bytes_per_s"] == pytest.approx(50_000)
    assert figures["sent_bytes_per_s"] == pytest.approx(2_000_000)
