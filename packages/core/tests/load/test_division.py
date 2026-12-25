from __future__ import annotations

from decimal import Decimal

import pytest
from support.estimating import SimpleGraph, resource

from stackweight.catalog import Catalog
from stackweight.estimate.model import Flow
from stackweight.graph.build import StackGraph
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.load.division import (
    BYTES_PROCESSED_KEY,
    division_costs,
    division_matrix,
    load_figures,
    usage_from_load,
)
from stackweight.load.drivers import LoadInputs, action_rates, resolve_drivers
from stackweight.load.routing import DemandFigure, Router, RoutingResult
from stackweight.load.trace import TraceStore
from stackweight.units import SECONDS_PER_MONTH


def route(defs: CompiledDefinitions, graph: StackGraph) -> RoutingResult:
    trace = TraceStore()
    rates = action_rates(defs, resolve_drivers(defs, LoadInputs(), trace), trace)
    return Router().route(defs, rates, graph, frozenset(), 3, trace)


@pytest.fixture(scope="module")
def routed(dating_defs: CompiledDefinitions, stack_graph: StackGraph) -> RoutingResult:
    return route(dating_defs, stack_graph)


@pytest.fixture(scope="session")
def builtin_catalog() -> Catalog:
    return Catalog.load_builtin()


def test_division_rows_sum_to_action_ops(stack_graph: StackGraph) -> None:
    defs = compile_definitions(
        """
version: 1
drivers:
  users: {kind: count, value: 100}
actions:
  act:
    rate: "drivers.users"
    ops: {api_request: 1, db_write: 2, bytes_in: 1KiB, cpu_ms: 5}
  other:
    rate: "drivers.users / 4"
    ops: {db_write: 1}
relations:
  - op: api_request
    to: "aws_instance.api[*]"
  - op: db_write
    to: "aws_db_instance.main"
  - op: bytes_in
    to: "aws_instance.api[*]"
  - op: cpu_ms
    to: "aws_instance.api[*]"
"""
    )
    m = division_matrix(route(defs, stack_graph))
    assert m.actions == ["act", "other"]
    assert m.resources == ["aws_db_instance.main", *[f"aws_instance.api[{i}]" for i in range(3)]]
    assert sum(m.ops_per_s[0]) == pytest.approx(100 * (1 + 2))
    assert sum(m.ops_per_s[1]) == pytest.approx(25)
    assert m.usd_per_month is None


def test_division_counts_every_hop(routed: RoutingResult) -> None:
    m = division_matrix(routed)
    row = dict(zip(m.resources, m.ops_per_s[m.actions.index("send_message")], strict=True))
    assert row["aws_lb.api"] == pytest.approx(1000)
    assert row["aws_db_instance.main"] == pytest.approx(2000)
    assert row["aws_db_instance.main#standby"] == pytest.approx(2000)
    assert "aws_nat_gateway.a" not in m.resources


def test_division_costs_split_by_share(routed: RoutingResult) -> None:
    m = division_costs(division_matrix(routed), {"aws_db_instance.main": [(Decimal("100"), {})]})
    assert m.usd_per_month is not None
    col = m.resources.index("aws_db_instance.main")
    shares = {a: m.usd_per_month[i][col] for i, a in enumerate(m.actions)}
    assert shares["send_message"] == pytest.approx(Decimal("80"))
    assert shares["upload_image"] == pytest.approx(Decimal("20"))
    assert sum(row[m.resources.index("aws_lb.api")] for row in m.usd_per_month) == 0


def test_division_costs_of_empty_matrix() -> None:
    empty = RoutingResult(demand={}, op_rates={}, flows=[], unserved=[], edges=[])
    m = division_costs(division_matrix(empty), {})
    assert m.usd_per_month == []


def test_load_figures_name_dimensions_and_operations(routed: RoutingResult) -> None:
    figures = load_figures(routed)
    cdn = figures["aws_cloudfront_distribution.media"]
    assert cdn["object_get_per_s"] == pytest.approx(500)
    assert cdn["bytes_out_per_s"] == pytest.approx(500 * 500 * 1024)


def test_usage_maps_s3_puts_to_monthly_requests(
    routed: RoutingResult, stack_graph: StackGraph, builtin_catalog: Catalog
) -> None:
    usage = usage_from_load(routed, stack_graph, builtin_catalog)
    assert usage["aws_s3_bucket.media"]["put_requests_per_month"] == pytest.approx(500 * 730 * 3600)
    assert usage["aws_s3_bucket.media"]["get_requests_per_month"] == pytest.approx(
        25 * SECONDS_PER_MONTH
    )
    cdn = usage["aws_cloudfront_distribution.media"]
    assert cdn["bytes_out_per_month"] == pytest.approx(500 * 500 * 1024 * SECONDS_PER_MONTH)
    assert usage["aws_lb.api"]["bytes_processed_per_month"] == pytest.approx(
        (1000 * 2048 + 500 * 500 * 1024) * SECONDS_PER_MONTH
    )


def test_nat_processed_bytes_from_via_flows(
    routed: RoutingResult, stack_graph: StackGraph, builtin_catalog: Catalog
) -> None:
    usage = usage_from_load(routed, stack_graph, builtin_catalog)
    nat = usage["aws_nat_gateway.a"][BYTES_PROCESSED_KEY]
    assert nat == pytest.approx(1000 * 4096 * SECONDS_PER_MONTH)


def test_mapping_wins_over_via_flows(stack_graph: StackGraph, builtin_catalog: Catalog) -> None:
    demand = DemandFigure(per_s_avg=1, per_s_peak=1, trace_id="n1", by_action={})
    routed = RoutingResult(
        demand={("aws_lb.api", "network_bps"): demand},
        op_rates={},
        flows=[
            Flow(source="a", target="internet", via="aws_lb.api", bytes_per_month=5),
            Flow(source="a", target="internet", via="aws_nat_gateway.a", bytes_per_month=7),
            Flow(source="a", target="internet", via="gone.x", bytes_per_month=5),
        ],
        unserved=[],
        edges=[],
    )
    assert usage_from_load(routed, stack_graph, builtin_catalog) == {
        "aws_lb.api": {BYTES_PROCESSED_KEY: SECONDS_PER_MONTH},
        "aws_nat_gateway.a": {BYTES_PROCESSED_KEY: 7},
    }


def test_dynamodb_request_units_count_units_not_calls(builtin_catalog: Catalog) -> None:
    graph = SimpleGraph(
        [resource("aws_dynamodb_table.orders", attrs={"billing_mode": "PAY_PER_REQUEST"})]
    )
    defs = compile_definitions(
        """
version: 1
drivers:
  users: {kind: count, value: 10}
actions:
  act:
    rate: "drivers.users"
    ops: {db_read: 1, db_write: 1}
relations:
  - {op: db_read, to: aws_dynamodb_table.orders, bytes_each: 9KiB}
  - {op: db_write, to: aws_dynamodb_table.orders, bytes_each: 1500}
"""
    )
    trace = TraceStore()
    rates = action_rates(defs, resolve_drivers(defs, LoadInputs(), trace), trace)
    routed = Router().route(defs, rates, graph, frozenset(), 1, trace)
    usage = usage_from_load(routed, graph, builtin_catalog)["aws_dynamodb_table.orders"]
    # A 9 KiB eventually consistent read is three 4 KB units at half each; a 1,500 byte
    # write is two 1 KB units.
    assert usage["read_request_units_per_month"] == pytest.approx(10 * 1.5 * SECONDS_PER_MONTH)
    assert usage["write_request_units_per_month"] == pytest.approx(10 * 2 * SECONDS_PER_MONTH)


def _serverless_usage(ops: str, latency: str, graph: SimpleGraph, catalog: Catalog) -> dict:
    defs = compile_definitions(
        f"""
version: 1
drivers:
  users: {{kind: count, value: 10}}
actions:
  act:
    rate: "drivers.users"
    ops: {ops}
    latency_ms: {latency}
relations:
  - {{op: function_invocation, to: aws_lambda_function.f}}
  - {{op: function_ms, to: aws_lambda_function.f}}
  - {{op: api_request, to: google_cloud_run_v2_service.r}}
"""
    )
    trace = TraceStore()
    rates = action_rates(defs, resolve_drivers(defs, LoadInputs(), trace), trace)
    routed = Router().route(defs, rates, graph, frozenset(), 1, trace)
    return usage_from_load(routed, graph, catalog)


def test_function_time_comes_from_latency_or_function_ms(builtin_catalog: Catalog) -> None:
    graph = SimpleGraph(
        [resource("aws_lambda_function.f"), resource("google_cloud_run_v2_service.r")]
    )
    by_latency = _serverless_usage(
        "{function_invocation: 1, api_request: 1}", "120.4ms", graph, builtin_catalog
    )
    # Billed per whole millisecond: 121 ms per call.
    assert by_latency["aws_lambda_function.f"]["invocation_ms_per_month"] == pytest.approx(
        10 * 121 * SECONDS_PER_MONTH
    )
    assert by_latency["google_cloud_run_v2_service.r"]["request_ms_per_month"] == pytest.approx(
        10 * 121 * SECONDS_PER_MONTH
    )
    by_work = _serverless_usage(
        "{function_invocation: 1, function_ms: 40ms}", "500ms", graph, builtin_catalog
    )
    assert by_work["aws_lambda_function.f"]["invocation_ms_per_month"] == pytest.approx(
        10 * 40 * SECONDS_PER_MONTH
    )
