from __future__ import annotations

import textwrap

import pytest

from stackweight.graph.build import StackGraph
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.load.drivers import LoadInputs, action_rates, resolve_drivers
from stackweight.load.operations import Dimension
from stackweight.load.routing import Hop, Router, RoutingResult
from stackweight.load.trace import TraceStore
from stackweight.models.graph import EdgeKind
from stackweight.units import SECONDS_PER_MONTH

INSTANCES = [f"aws_instance.api[{i}]" for i in range(3)]


def route(
    defs: CompiledDefinitions,
    graph: StackGraph,
    excluded: frozenset[str] = frozenset(),
    peak_factor: float = 3,
) -> tuple[RoutingResult, TraceStore]:
    trace = TraceStore()
    drivers = resolve_drivers(defs, LoadInputs(), trace)
    rates = action_rates(defs, drivers, trace)
    return Router().route(defs, rates, graph, excluded, peak_factor, trace), trace


def compiled(relations: str, ops: str = "{api_request: 1}", extra: str = "") -> CompiledDefinitions:
    text = f"""
version: 1
drivers:
  users: {{kind: count, value: 100}}
actions:
  act:
    rate: "drivers.users"
    ops: {ops}
{extra}
relations:
{textwrap.indent(textwrap.dedent(relations), "  ")}
"""
    return compile_definitions(text)


@pytest.fixture(scope="module")
def routed(dating_defs: CompiledDefinitions, stack_graph: StackGraph) -> RoutingResult:
    return route(dating_defs, stack_graph)[0]


def test_even_split_across_instances(routed: RoutingResult) -> None:
    for address in INSTANCES:
        figure = routed.demand[(address, Dimension.API_REQUEST_PER_S)]
        assert figure.per_s_avg == pytest.approx(500)


def test_then_hop_passes_through_lb(routed: RoutingResult) -> None:
    assert ("aws_lb.api", Dimension.API_REQUEST_PER_S) in routed.demand
    figure = routed.demand[("aws_lb.api", Dimension.API_REQUEST_PER_S)]
    assert figure.per_s_avg == pytest.approx(1500)
    assert figure.by_action == pytest.approx({"send_message": 1000, "upload_image": 500})


def test_replicate_to_standby(routed: RoutingResult) -> None:
    standby = routed.demand[("aws_db_instance.main#standby", Dimension.DB_WRITE_PER_S)]
    assert standby.per_s_avg == pytest.approx(2500)
    main = routed.demand[("aws_db_instance.main", Dimension.DB_WRITE_PER_S)]
    assert main.per_s_avg == pytest.approx(2500)


def test_miss_ratio_to_origin(routed: RoutingResult) -> None:
    gets = routed.demand[("aws_s3_bucket.media", Dimension.OBJECT_GET_PER_S)]
    assert gets.per_s_avg == pytest.approx(25)
    cdn = routed.demand[("aws_cloudfront_distribution.media", Dimension.OBJECT_GET_PER_S)]
    assert cdn.per_s_avg == pytest.approx(500)


def test_peak_uses_peak_factor(routed: RoutingResult) -> None:
    d = routed.demand[("aws_db_instance.main", Dimension.DB_WRITE_PER_S)]
    assert d.per_s_peak == pytest.approx(d.per_s_avg * 3)


def test_storage_growth_is_monthly_and_has_no_peak(routed: RoutingResult) -> None:
    d = routed.demand[("aws_db_instance.main", Dimension.STORAGE_BYTES)]
    assert d.per_s_avg == pytest.approx(1000 * 2048 * SECONDS_PER_MONTH)
    assert d.per_s_peak == d.per_s_avg


def test_network_demand_from_byte_operations(routed: RoutingResult) -> None:
    lb = routed.demand[("aws_lb.api", Dimension.NETWORK_BPS)]
    assert lb.per_s_avg == pytest.approx(1000 * 2048 + 500 * 500 * 1024)
    cpu = routed.demand[("aws_instance.api[0]", Dimension.CPU_MS_PER_S)]
    assert cpu.per_s_avg == pytest.approx(500 * 40 / 3)


def test_via_relation_sends_push_bytes_through_nat(routed: RoutingResult) -> None:
    nat = routed.demand[("aws_nat_gateway.a", Dimension.NETWORK_BPS)]
    assert nat.per_s_avg == pytest.approx(1000 * 4096)
    out = [f for f in routed.flows if f.via == "aws_nat_gateway.a"]
    assert {f.source for f in out} == set(INSTANCES)
    assert {f.target for f in out} == {"internet"}
    assert sum(f.bytes_per_month for f in out) == pytest.approx(1000 * 4096 * SECONDS_PER_MONTH)


def test_cross_zone_flow_to_the_gateway(routed: RoutingResult) -> None:
    # api[1] runs in eu-west-1b; the only NAT gateway is in eu-west-1a.
    hop = [f for f in routed.flows if f.target == "aws_nat_gateway.a"]
    assert [f.source for f in hop] == ["aws_instance.api[1]"]
    assert hop[0].via is None
    assert hop[0].bytes_per_month == pytest.approx(1000 * 4096 / 3 * SECONDS_PER_MONTH)


def test_bytes_out_flows_towards_clients(routed: RoutingResult) -> None:
    egress = [f for f in routed.flows if f.source == "aws_cloudfront_distribution.media"]
    assert [f.target for f in egress] == ["internet"]
    assert egress[0].bytes_per_month == pytest.approx(500 * 500 * 1024 * SECONDS_PER_MONTH)
    origin = [f for f in routed.flows if f.source == "aws_s3_bucket.media"]
    assert origin[0].target == "aws_cloudfront_distribution.media"
    assert origin[0].bytes_per_month == pytest.approx(0.05 * 500 * 500 * 1024 * SECONDS_PER_MONTH)


def test_operations_start_where_api_requests_end(routed: RoutingResult) -> None:
    pairs = {(e.source, e.target, e.attribute) for e in routed.edges}
    assert all(e.kind is EdgeKind.DATA_FLOW for e in routed.edges)
    assert ("aws_lb.api", "aws_instance.api[0]", "api_request") in pairs
    assert ("aws_instance.api[0]", "aws_db_instance.main", "db_write") in pairs
    assert ("aws_db_instance.main", "aws_db_instance.main#standby", "db_write") in pairs
    assert ("aws_instance.api[2]", "aws_s3_bucket.media", "object_put") in pairs
    # view_image makes no API request, so its gets start outside the stack.
    assert not any(t == "aws_cloudfront_distribution.media" and s in INSTANCES for s, t, _ in pairs)


def test_op_rates_record_handled_operations(routed: RoutingResult) -> None:
    rates = routed.op_rates[("aws_s3_bucket.media", "object_put")]
    assert rates == pytest.approx({"upload_image": 500})
    assert ("aws_nat_gateway.a", "push_notification") not in routed.op_rates


def test_excluded_target_reports_unserved_demand(
    dating_defs: CompiledDefinitions, stack_graph: StackGraph
) -> None:
    r, _ = route(dating_defs, stack_graph, excluded=frozenset({"aws_s3_bucket.media"}))
    assert any(u.reason == "target_excluded" and u.operation == "object_put" for u in r.unserved)
    lost = next(u for u in r.unserved if u.operation == "object_put")
    assert lost.per_s_avg == pytest.approx(500)
    assert lost.target == "aws_s3_bucket.media"
    assert ("aws_s3_bucket.media", Dimension.OBJECT_PUT_PER_S) not in r.demand


def test_excluded_instance_redistributes_even_split(
    dating_defs: CompiledDefinitions, stack_graph: StackGraph
) -> None:
    r, _ = route(dating_defs, stack_graph, excluded=frozenset({"aws_instance.api[2]"}))
    assert r.demand[("aws_instance.api[0]", Dimension.API_REQUEST_PER_S)].per_s_avg == 750
    assert not [u for u in r.unserved if u.operation == "api_request"]


def test_excluded_replica_is_unserved(
    dating_defs: CompiledDefinitions, stack_graph: StackGraph
) -> None:
    r, _ = route(dating_defs, stack_graph, excluded=frozenset({"aws_db_instance.main#standby"}))
    lost = [u for u in r.unserved if u.operation == "db_write"]
    assert {u.target for u in lost} == {"aws_db_instance.main#standby"}
    assert sum(u.per_s_avg for u in lost) == pytest.approx(2500)


def test_unmatched_target_is_unserved_no_match(stack_graph: StackGraph) -> None:
    defs = compiled('- op: api_request\n  to: "aws_lb.missing"\n')
    r, _ = route(defs, stack_graph)
    assert [(u.reason, u.target, u.per_s_avg) for u in r.unserved] == [
        ("no_match", "aws_lb.missing", 100)
    ]


def test_by_zone_keeps_traffic_in_zone(stack_graph: StackGraph) -> None:
    defs = compiled(
        """
        - op: api_request
          to: "aws_instance.api[*]"
        - op: db_write
          to: "aws_route_table_association.private[*]"
          split: by_zone
        """,
        ops="{api_request: 1, db_write: 1}",
    )
    r, _ = route(defs, stack_graph)
    pairs = {(e.source, e.target) for e in r.edges if e.attribute == "db_write"}
    assert pairs == {
        ("aws_instance.api[0]", 'aws_route_table_association.private["a"]'),
        ("aws_instance.api[1]", 'aws_route_table_association.private["b"]'),
        ("aws_instance.api[2]", 'aws_route_table_association.private["a"]'),
    }
    a = r.demand[('aws_route_table_association.private["a"]', Dimension.DB_WRITE_PER_S)]
    assert a.per_s_avg == pytest.approx(200 / 3)


def test_by_zone_crosses_zones_when_none_is_local(stack_graph: StackGraph) -> None:
    defs = compiled(
        """
        - op: api_request
          to: "aws_instance.api[*]"
        - op: bytes_out
          to: "aws_nat_gateway.a"
          split: by_zone
        """,
        ops="{api_request: 1, bytes_out: 1KiB}",
    )
    r, _ = route(defs, stack_graph)
    flows = {(f.source, f.target) for f in r.flows}
    assert ("aws_nat_gateway.a", "aws_instance.api[1]") in flows


def test_weighted_split(stack_graph: StackGraph) -> None:
    defs = compiled(
        """
        - op: api_request
          to: "aws_instance.api[*]"
          split: weighted
          weights: {"aws_instance.api[0]": 3, "aws_instance.api[1]": 1}
        """
    )
    r, _ = route(defs, stack_graph)
    assert r.demand[("aws_instance.api[0]", Dimension.API_REQUEST_PER_S)].per_s_avg == 75
    assert ("aws_instance.api[2]", Dimension.API_REQUEST_PER_S) not in r.demand


def test_all_split_gives_every_target_the_full_rate(stack_graph: StackGraph) -> None:
    defs = compiled('- op: api_request\n  to: "aws_instance.api[*]"\n  split: all\n')
    r, _ = route(defs, stack_graph)
    for address in INSTANCES:
        assert r.demand[(address, Dimension.API_REQUEST_PER_S)].per_s_avg == 100


def test_concurrency_uses_latency(stack_graph: StackGraph) -> None:
    defs = compiled(
        '- op: db_connection\n  to: "aws_db_instance.main"\n',
        ops="{db_connection: 1}\n    latency_ms: 50ms",
    )
    r, _ = route(defs, stack_graph)
    assert r.demand[("aws_db_instance.main", Dimension.CONNECTIONS)].per_s_avg == pytest.approx(5)


def test_concurrency_without_latency_warns(stack_graph: StackGraph) -> None:
    defs = compiled('- op: memory_mb\n  to: "aws_instance.api[*]"\n', ops="{memory_mb: 64}")
    r, _ = route(defs, stack_graph)
    assert not r.demand
    assert any(d.path == "actions.act.latency_ms" for d in r.diagnostics)


def test_unrouted_operation_warns(stack_graph: StackGraph) -> None:
    defs = compiled('- op: api_request\n  to: "aws_lb.api"\n', ops="{api_request: 1, db_read: 1}")
    r, _ = route(defs, stack_graph)
    assert [d.path for d in r.diagnostics] == ["ops.db_read"]


def test_via_without_bytes_warns(stack_graph: StackGraph) -> None:
    defs = compiled('- op: api_request\n  via: "aws_nat_gateway.a"\n')
    r, _ = route(defs, stack_graph)
    assert [d.path for d in r.diagnostics] == ["relations[0].bytes_each"]
    assert not r.flows


def test_via_from_outside_the_stack_starts_at_the_gateway(stack_graph: StackGraph) -> None:
    defs = compiled(
        '- op: push_notification\n  via: "aws_nat_gateway.a"\n  bytes_each: 1KiB\n',
        ops="{push_notification: 1}",
    )
    r, _ = route(defs, stack_graph)
    assert [(f.source, f.target, f.via) for f in r.flows] == [
        ("aws_nat_gateway.a", "internet", "aws_nat_gateway.a")
    ]


def test_via_with_target_marks_first_hop_flows(stack_graph: StackGraph) -> None:
    defs = compiled(
        '- op: bytes_in\n  to: "aws_s3_bucket.media"\n  via: "aws_nat_gateway.a"\n',
        ops="{bytes_in: 1KiB}",
    )
    r, _ = route(defs, stack_graph)
    assert [(f.source, f.target, f.via) for f in r.flows] == [
        ("internet", "aws_s3_bucket.media", "aws_nat_gateway.a")
    ]


def test_via_with_target_adds_the_leg_to_a_gateway_in_another_zone(
    stack_graph: StackGraph,
) -> None:
    # api[1] runs in eu-west-1b; the NAT gateway is in eu-west-1a. Its S3 uploads through the
    # gateway also cross zones on the way there.
    defs = compiled(
        """
        - op: api_request
          to: "aws_lb.api"
          then: {to: "aws_instance.api[*]", split: even}
        - op: object_put
          to: "aws_s3_bucket.media"
          via: "aws_nat_gateway.a"
          bytes_each: 1MiB
        """,
        ops="{api_request: 1, object_put: 1}",
    )
    r, _ = route(defs, stack_graph)
    legs = [f for f in r.flows if f.target == "aws_nat_gateway.a"]
    assert [(f.source, f.via) for f in legs] == [("aws_instance.api[1]", None)]
    assert legs[0].bytes_per_month == pytest.approx(100 * 1024**2 / 3 * SECONDS_PER_MONTH)
    through = [f for f in r.flows if f.via == "aws_nat_gateway.a"]
    assert {f.source for f in through} == set(INSTANCES)
    assert {f.target for f in through} == {"aws_s3_bucket.media"}


def test_trace_links_demand_to_actions(routed: RoutingResult, dating_defs, stack_graph) -> None:
    r, trace = route(dating_defs, stack_graph)
    figure = r.demand[("aws_db_instance.main", Dimension.DB_WRITE_PER_S)]
    node = trace.get(figure.trace_id)
    assert node.value == pytest.approx(2500)
    labels = {trace.get(c).label for c in node.children}
    assert labels == {"db_write from send_message", "db_write from upload_image"}
    assert "send_message.db_write" in (node.expression or "")


def _hop(r: RoutingResult, source: str, target: str, op: str) -> Hop:
    return next(h for h in r.hops if (h.source, h.target, h.operation) == (source, target, op))


def test_hops_enter_from_the_internet_with_each_action_share(routed: RoutingResult) -> None:
    entry = _hop(routed, "internet", "aws_lb.api", "api_request")
    assert entry.unit == "ops/s"
    assert entry.per_s_avg == pytest.approx(1500)
    assert entry.by_action == pytest.approx({"send_message": 1000, "upload_image": 500})


def test_hops_follow_each_split_and_miss(routed: RoutingResult) -> None:
    for address in INSTANCES:
        assert _hop(routed, "aws_lb.api", address, "api_request").per_s_avg == pytest.approx(500)
        writes = _hop(routed, address, "aws_db_instance.main", "db_write")
        assert writes.per_s_avg == pytest.approx(2500 / 3)
    miss = _hop(routed, "aws_cloudfront_distribution.media", "aws_s3_bucket.media", "object_get")
    assert miss.per_s_avg == pytest.approx(25)
    replica = _hop(routed, "aws_db_instance.main", "aws_db_instance.main#standby", "db_write")
    assert replica.per_s_avg == pytest.approx(2500)


def test_via_only_hops_leave_through_the_gateway(routed: RoutingResult) -> None:
    into = [h for h in routed.hops if h.target == "aws_nat_gateway.a"]
    assert {h.source for h in into} == set(INSTANCES)
    assert sum(h.per_s_avg for h in into) == pytest.approx(1000)
    out = _hop(routed, "aws_nat_gateway.a", "internet", "push_notification")
    assert out.per_s_avg == pytest.approx(1000)


def test_hops_carry_units_and_skip_self_loops(routed: RoutingResult) -> None:
    units = {h.operation: h.unit for h in routed.hops}
    assert units["bytes_in"] == "B/s"
    assert units["api_request"] == "ops/s"
    # The API servers' own CPU time stays on them: no hop carries it.
    assert "cpu_ms" not in units
    assert all(h.source != h.target for h in routed.hops)
    assert all(h.per_s_avg > 0 for h in routed.hops)


def test_excluded_target_gets_no_hop(dating_defs, stack_graph) -> None:
    r, _ = route(dating_defs, stack_graph, excluded=frozenset({"aws_s3_bucket.media"}))
    assert all("aws_s3_bucket.media" not in (h.source, h.target) for h in r.hops)


def test_result_without_hops_still_loads() -> None:
    empty = RoutingResult.model_validate(
        {"demand": {}, "op_rates": {}, "flows": [], "unserved": [], "edges": []}
    )
    assert empty.hops == []


def test_result_round_trips_through_json(routed: RoutingResult) -> None:
    text = routed.model_dump_json()
    assert '"aws_lb.api|api_request_per_s"' in text
    again = RoutingResult.model_validate_json(text)
    assert again == routed


def test_routing_is_deterministic(dating_defs, stack_graph) -> None:
    a, _ = route(dating_defs, stack_graph)
    b, _ = route(dating_defs, stack_graph)
    assert a.model_dump_json() == b.model_dump_json()


def test_database_calls_carry_assumed_bytes_to_the_first_hop(stack_graph: StackGraph) -> None:
    defs = compiled(
        """
        - op: api_request
          to: "aws_lb.api"
          then: {to: "aws_instance.api[*]", split: even}
        - op: db_read
          to: "aws_db_instance.main"
        - op: db_write
          to: "aws_db_instance.main"
          bytes_each: 3KiB
          replicate_to: "aws_db_instance.main#standby"
        """,
        ops="{api_request: 1, db_read: 2, db_write: 1}",
    )
    r, _ = route(defs, stack_graph)
    reads = [f for f in r.flows if f.target == "aws_db_instance.main" and f.assumed]
    assert {f.source for f in reads} == set(INSTANCES)
    assert sum(f.bytes_per_month for f in reads) == pytest.approx(
        100 * 2 * 2048 * SECONDS_PER_MONTH
    )
    writes = [f for f in r.flows if f.target == "aws_db_instance.main" and not f.assumed]
    assert sum(f.bytes_per_month for f in writes) == pytest.approx(100 * 3072 * SECONDS_PER_MONTH)
    # Replication to the standby is the database's own traffic: no flow.
    assert not [f for f in r.flows if f.target == "aws_db_instance.main#standby"]


def test_request_units_follow_item_size_and_consistency(stack_graph: StackGraph) -> None:
    defs = compiled(
        """
        - op: db_read
          to: "aws_db_instance.main"
        - op: db_read
          actions: [strong]
          to: "aws_db_instance.main"
          bytes_each: 6KiB
          consistency: strong
        - op: db_write
          to: "aws_db_instance.main"
          bytes_each: 2500
          consistency: transactional
        """,
        ops="{db_read: 1, db_write: 1}",
        extra='  strong:\n    rate: "drivers.users"\n    ops: {db_read: 1}\n',
    )
    r, _ = route(defs, stack_graph)
    units = r.request_units
    # 100 eventually consistent 2 KiB reads (half a unit each), 100 strong 6 KiB reads (two).
    assert units[("aws_db_instance.main", "db_read")] == pytest.approx(100 * 0.5 + 100 * 2)
    # 100 transactional writes of 2,500 bytes: three 1 KB units, doubled.
    assert units[("aws_db_instance.main", "db_write")] == pytest.approx(100 * 6)
