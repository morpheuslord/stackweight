"""What each platform documents about its limits shows in a simulation."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from support.estimating import MemoryPrices, resource
from support.scenarios import make_stack

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.estimate.automatic import RUNNING_SHARES, automatic_discounts
from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.profiles import parse_profile
from stackweight.timeline.result import Finding, LimitSeries, Timeline

CATALOG, LIBRARY = Catalog.load_builtin(), LibraryBenchmarks.load_builtin()


def play(
    items: list[Resource] | ParsedStack, rate: float, request: str, profile: str, extra: str = "",
    prices: MemoryPrices | None = None,
) -> Timeline:  # fmt: skip
    """Simulate one action, ``go``, at ``rate`` a second."""
    text = f"""
version: 1
drivers: {{rate: {{kind: count, value: {rate}}}}}
actions:
  go:
    rate: drivers.rate
    {request}
{extra}
"""
    stack = items if isinstance(items, ParsedStack) else make_stack(items)
    scenario = Scenario(name="x", load_inputs=LoadInputs(load_profile=parse_profile(profile)))
    evaluation = Evaluator(CATALOG, prices or MemoryPrices(), LIBRARY).evaluate(
        stack, scenario, compile_definitions(text), with_sweep=False
    )
    assert evaluation.timeline is not None
    return evaluation.timeline


def limit(timeline: Timeline, name: str) -> LimitSeries:
    return next(u for u in timeline.limits if u.limit == name)


def finding(timeline: Timeline, kind: str) -> Finding:
    return next(f for f in timeline.findings if f.kind == kind)


@pytest.mark.follows("aws_lambda_function: environments on demand")
def test_a_function_is_throttled_at_the_account_quota() -> None:
    request = "request: {at: aws_lambda_function.f, steps: [{do: compute, time: 500ms}]}"
    timeline = play([resource("aws_lambda_function.f")], 500, request, "spike:to=5")
    found = finding(timeline, "throttled")
    assert found.address == "aws_lambda_function.f"
    assert found.worst == pytest.approx(1.25, rel=0.05), "1,250 runs at once, 1,000 allowed"
    assert "account concurrency quota of 1,000" in found.message
    assert found.fixes[0].holds
    assert timeline.summary.failed > 0


def test_a_queue_reads_faster_minute_by_minute() -> None:
    items = [resource("aws_lambda_function.f"), resource("aws_sqs_queue.q")]
    request = """runs_on: aws_lambda_function.f
    request: {steps: [{do: queue_message, to: aws_sqs_queue.q, wait: 0ms},
                      {do: compute, time: 1s}]}"""
    timeline = play(items, 1, request, "ramp:to=1200,rise=1s,at=60,hold=1h")
    pool = next(p for p in timeline.pools if p.address == "aws_lambda_function.f")
    at = {round(t): n for t, n in zip(timeline.times_s, pool.serving, strict=True)}
    after = next(n for t, n in at.items() if 170 <= t <= 190)
    # 5 at once to start, 300 more a minute: about 600 after two minutes.
    assert after == pytest.approx(600, rel=0.25)
    assert max(pool.oldest_s or [0]) > 60
    assert timeline.summary.failed == 0


def test_provisioned_capacity_lasts_five_minutes_beyond_its_rate() -> None:
    table = {"billing_mode": "PROVISIONED", "read_capacity": 100, "write_capacity": 10}
    items = [resource("aws_instance.a"), resource("aws_dynamodb_table.t", attrs=table)]
    request = """request: {at: aws_instance.a, steps: [{do: db_read, to: aws_dynamodb_table.t}]}"""
    # Eventually consistent reads of up to 4 KB take half a unit: 40 of 100 are used at first.
    timeline = play(items, 80, request, "ramp:to=5,rise=1s,at=600,hold=1h")
    found = finding(timeline, "throttled")
    # 30,000 units saved, spent at 100 a second beyond the rate.
    assert found.at_s == pytest.approx(900, abs=30)
    credits = limit(timeline, "db_read_per_s").credits
    assert credits is not None
    assert min(credits) == 0


@pytest.mark.follows("aws_dynamodb_table: throughput on demand")
def test_an_on_demand_table_serves_twice_its_last_peak() -> None:
    items = [
        resource("aws_instance.a"),
        resource("aws_dynamodb_table.t", attrs={"billing_mode": "PAY_PER_REQUEST"}),
    ]
    request = """request: {at: aws_instance.a, steps: [{do: db_write, to: aws_dynamodb_table.t}]}"""
    timeline = play(items, 1000, request, "ramp:to=6,rise=1s,at=600,hold=2h")
    found = finding(timeline, "throttled")
    assert found.at_s == pytest.approx(600, abs=30), "6,000 a second is more than the first 4,000"
    assert 1700 < found.lasts_s < 2000, "half an hour later 4,000 is its last peak"


def test_a_burstable_instance_slows_down_or_pays() -> None:
    attrs = {"instance_type": "t3.medium"}
    request = "request: {at: aws_instance.a, steps: [{do: compute, time: 20ms}]}"
    size = "vcpus: 2"
    slow = play(
        [resource("aws_instance.a", attrs=attrs)], 15, request, "ramp:to=4,rise=1s,at=600,hold=20h",
        f"runtime: [{{target: aws_instance.a, {size}, unlimited_credits: false}}]",
    )  # fmt: skip
    gone = finding(slow, "credits_gone")
    # 576 credits; 1.2 CPUs used and 0.4 earned: 576 / 0.8 minutes.
    assert gone.at_s == pytest.approx(600 + 576 / 0.8 * 60, rel=0.05)
    assert "40% of its speed" not in gone.message
    assert "20% of its speed" in gone.message
    pays = play(
        [resource("aws_instance.a", attrs=attrs)], 15, request, "ramp:to=4,rise=1s,at=600,hold=20h",
        f"runtime: [{{target: aws_instance.a, {size}}}]",
    )  # fmt: skip
    assert finding(pays, "surplus_credits").severity == "costs"
    assert pays.summary.holds


@pytest.mark.follows("aws_rds_cluster_instance: serverless capacity")
def test_aurora_takes_minutes_to_double() -> None:
    scaling = {"serverlessv2_scaling_configuration": [{"min_capacity": 1, "max_capacity": 64}]}
    items = [resource("aws_instance.a"), resource("aws_rds_cluster.db", attrs=scaling)]
    request = """request: {at: aws_instance.a,
              steps: [{do: compute, to: aws_rds_cluster.db, time: 10ms}]}"""
    timeline = play(items, 10, request, "ramp:to=40,rise=1s,at=600,hold=1h")
    pool = next(p for p in timeline.pools if p.address == "aws_rds_cluster.db")
    reached = next(t for t, n in zip(timeline.times_s, pool.serving, strict=True) if n >= 16)
    # From 1 to 16 is four doublings of 147 seconds.
    assert reached - 600 == pytest.approx(4 * 147, rel=0.15)
    assert timeline.cost is None or timeline.cost.average_instances


def test_a_gateway_saves_requests_for_a_burst() -> None:
    api = resource("aws_apigatewayv2_api.a", attrs={"protocol_type": "HTTP"})
    items = [api, resource("aws_instance.a")]
    request = """request: {path: [aws_apigatewayv2_api.a], at: aws_instance.a,
              steps: [{do: call, to: service.x, wait: 1ms}]}"""
    timeline = play(
        items, 9000, request, "spike:to=1.2,rise=1s,at=60,hold=60s", "services: {x: {kind: api}}"
    )
    found = finding(timeline, "throttled")
    # 10,800 a second spend the 5,000 saved at 800 a second.
    assert found.at_s == pytest.approx(60 + 5000 / 800, abs=8)
    assert found.address == "aws_apigatewayv2_api.a"


def test_pods_wait_for_machines() -> None:
    pod = {"pod_cpu_limit": 1, "pod_cpu_request": 1, "pod_memory_limit_gib": 1}
    web = resource("kubernetes_deployment.web", attrs={"replicas": 2, **pod})
    request = "request: {at: kubernetes_deployment.web, steps: [{do: compute, time: 20ms}]}"
    extra = """runtime:
  - target: kubernetes_deployment.web
    scaling: {min: 2, max: 20, target: 60}
    hosts: {per_host: 2, count: 1, max: 10, ready_after: 2m}"""
    timeline = play([web], 50, request, "spike:to=6,rise=10s", extra)
    pool = next(p for p in timeline.pools if p.address == "kubernetes_deployment.web")
    assert pool.hosts is not None
    assert max(pool.serving) >= 9
    joined = next(t for t, n in zip(timeline.times_s, pool.serving, strict=True) if n > 2)
    # The spike starts at 1,800 s; a new machine needs two minutes and then the pod starts.
    assert 1800 + 120 < joined < 1800 + 420


NETWORK = """
resource "aws_vpc" "v" { cidr_block = "10.0.0.0/16" }
resource "aws_subnet" "public" { vpc_id = aws_vpc.v.id }
resource "aws_subnet" "private" { vpc_id = aws_vpc.v.id }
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
resource "aws_instance" "a" { subnet_id = aws_subnet.private.id }
"""


def test_new_connections_use_up_a_nat_gateways_ports(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(NETWORK, encoding="utf-8")
    stack = parse_stack(tmp_path, ParseOptions())
    request = """request: {at: aws_instance.a, steps: [{do: call, to: service.x, wait: 1s}]}"""
    timeline = play(stack, 20_000, request, "spike:to=3", "services: {x: {kind: api}}")
    # 20,000 calls of a second hold 20,000 of 55,000 connections; three times that is too many.
    found = finding(timeline, "full")
    assert found.address == "aws_nat_gateway.nat"
    assert found.worst == pytest.approx(60 / 55, rel=0.01)
    assert timeline.summary.failed > 0


def test_new_outbound_connections_use_up_a_web_apps_ports() -> None:
    items = [resource("azurerm_linux_web_app.a", attrs={})]
    request = """request: {at: azurerm_linux_web_app.a,
              steps: [{do: call, to: service.x, wait: 50ms}]}"""
    services = "services: {x: {kind: api}}"
    kept = play(items, 2, request, "steady", services)
    assert not any("ports" in u.limit for u in kept.limits), "too little used to be listed"
    fresh = "runtime: [{target: azurerm_linux_web_app.a, reuse_connections: false}]"
    opened = play(items, 2, request, "steady", f"{services}\n{fresh}")
    assert max(limit(opened, "ports to service.x").use) > 1


def test_reads_and_writes_share_a_containers_request_units() -> None:
    box = "azurerm_cosmosdb_sql_container.c"
    items = [resource("azurerm_linux_virtual_machine.a"), resource(box, attrs={"throughput": 1000})]
    request = f"""request: {{at: azurerm_linux_virtual_machine.a,
              steps: [{{do: db_read, to: {box}, receive: 1KB, times: 5}},
                      {{do: db_write, to: {box}, send: 1KB}}]}}"""
    timeline = play(items, 50, request, "spike:to=3")
    # Five reads of one unit and a write of five: 500 units at 50 a second, 1,500 at the peak.
    found = finding(timeline, "throttled")
    assert found.address == box
    assert found.worst == pytest.approx(1.5, rel=0.03)
    assert "1,000 RU/s" in found.message
    scaled = resource(box, attrs={"autoscale_settings": [{"max_throughput": 4000}]})
    assert play([items[0], scaled], 50, request, "spike:to=3").summary.holds


def test_a_scaled_google_group_keeps_how_long_each_size_lasts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its sustained use discount follows from that, not from the average number of machines."""
    seen: list[list[float]] = []

    def keep(resources: Mapping[str, Resource]) -> None:
        for found in resources.values():
            shares = found.attributes.get(RUNNING_SHARES)
            if shares is not None and isinstance(shares.value, list):
                seen.append([float(str(n)) for n in shares.value])

    def discounts(*args: Any, **kwargs: Any) -> list[Any]:
        keep(args[4])
        return automatic_discounts(*args, **kwargs)

    monkeypatch.setattr("stackweight.estimate.engine.automatic_discounts", discounts)
    group = resource(
        "google_compute_instance_group_manager.web",
        attrs={"target_size": 2, "machine_type": "n1-standard-4"},
    )
    extra = """runtime:
  - target: google_compute_instance_group_manager.web
    scaling: {min: 2, max: 20, metric: requests, target: 250}
"""
    request = (
        "request: {at: google_compute_instance_group_manager.web, "
        "steps: [{do: compute, time: 20ms}]}"
    )
    timeline = play([group], 800, request, "day:peak=2", extra)
    grown = next(p for p in timeline.pools if p.address == group.address)
    assert max(grown.serving) > min(grown.serving)
    shares = seen[-1]
    assert sum(shares) == pytest.approx(1)
    assert shares == sorted(shares, reverse=True)
    assert shares[0] > 0.3


def test_what_is_free_is_not_the_cost_of_a_server_without_a_price() -> None:
    """A price file with the CPU credits alone gave a cost of 0.00 USD for the day."""
    server = resource(
        "aws_instance.a", attrs={"instance_type": "t3.medium", "operating_system": "Linux"}
    )
    credits_only = MemoryPrices().add(
        "credits", "0.05", unit="vCPU-Hours", productFamily="CPU Credits", operatingSystem="Linux",
        usagetype="CPUCredits:t3",
    )  # fmt: skip
    request = "request: {at: aws_instance.a, steps: [{do: compute, time: 1ms}]}"
    assert play([server], 5, request, "steady:hold=10m", prices=credits_only).cost is None
