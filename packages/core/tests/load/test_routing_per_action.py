"""Per-action routing: ``actions`` on relations, ``runs_on``, ``miss_to`` hops and selectors.

All run against the dating-app graph (three API instances behind ``aws_lb.api``, a Multi-AZ
database with its derived standby, a bucket behind a CloudFront distribution and a NAT
gateway).
"""

from __future__ import annotations

import pytest

from stackweight.graph.build import StackGraph
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.load.drivers import LoadInputs, action_rates, resolve_drivers
from stackweight.load.operations import Dimension
from stackweight.load.routing import Router, RoutingResult
from stackweight.load.schema import DefinitionError
from stackweight.load.trace import TraceStore

INSTANCES = [f"aws_instance.api[{i}]" for i in range(3)]
API_ROUTE = """
  - op: api_request
    to: aws_lb.api
    then: {to: aws_instance.api, split: even}
"""


def route(defs: CompiledDefinitions, graph: StackGraph) -> RoutingResult:
    trace = TraceStore()
    rates = action_rates(defs, resolve_drivers(defs, LoadInputs(), trace), trace)
    return Router().route(defs, rates, graph, frozenset(), 2.0, trace)


def defs(actions: str, relations: str) -> CompiledDefinitions:
    return compile_definitions(
        "version: 1\n"
        "drivers:\n  users: {kind: count, value: 100}\n"
        f"actions:\n{actions}\n"
        f"relations:\n{relations}\n"
    )


def demand(r: RoutingResult, address: str, dimension: str) -> float:
    figure = r.demand.get((address, dimension))
    return figure.per_s_avg if figure is not None else 0.0


def test_relation_actions_take_only_their_actions(stack_graph: StackGraph) -> None:
    d = defs(
        """
  view: {rate: "drivers.users", ops: {object_get: 1}}
  sync: {rate: "drivers.users * 2", ops: {object_get: 1}}
""",
        """
  - op: object_get
    to: aws_cloudfront_distribution.media
    miss_ratio: 0.1
    miss_to: aws_s3_bucket.media
  - op: object_get
    actions: [sync]
    to: aws_s3_bucket.media
""",
    )
    r = route(d, stack_graph)
    cdn = r.demand[("aws_cloudfront_distribution.media", Dimension.OBJECT_GET_PER_S)]
    assert cdn.by_action == pytest.approx({"view": 100})
    bucket = r.demand[("aws_s3_bucket.media", Dimension.OBJECT_GET_PER_S)]
    assert bucket.by_action == pytest.approx({"view": 10, "sync": 200})


def test_action_no_relation_takes_is_warned(stack_graph: StackGraph) -> None:
    d = defs(
        """
  a: {rate: "drivers.users", ops: {object_get: 1}}
  b: {rate: "drivers.users", ops: {object_get: 1}}
""",
        """
  - op: object_get
    actions: [a]
    to: aws_s3_bucket.media
""",
    )
    r = route(d, stack_graph)
    assert [x.path for x in r.diagnostics] == ["actions.b.ops.object_get"]
    bucket = r.demand[("aws_s3_bucket.media", Dimension.OBJECT_GET_PER_S)]
    assert bucket.by_action == pytest.approx({"a": 100})


def test_api_route_per_action(stack_graph: StackGraph) -> None:
    """An action's other operations start where its own API requests end."""
    d = defs(
        """
  web: {rate: "drivers.users", ops: {api_request: 1, db_write: 1}}
  edge: {rate: "drivers.users", ops: {api_request: 1, db_write: 1}}
""",
        API_ROUTE
        + """
  - op: api_request
    actions: [edge]
    to: aws_cloudfront_distribution.media
  - op: db_write
    to: aws_db_instance.main
""",
    )
    r = route(d, stack_graph)
    sources = {(h.source, h.target, h.operation) for h in r.hops if h.operation == "db_write"}
    assert sources == {
        *((i, "aws_db_instance.main", "db_write") for i in INSTANCES),
        ("aws_cloudfront_distribution.media", "aws_db_instance.main", "db_write"),
    }


def test_runs_on_starts_operations_on_those_resources(stack_graph: StackGraph) -> None:
    d = defs(
        """
  web: {rate: "drivers.users", ops: {api_request: 1}}
  job:
    rate: "drivers.users"
    runs_on: aws_instance.api
    ops: {db_write: 3, cpu_ms: 30ms}
""",
        API_ROUTE
        + """
  - op: db_write
    to: aws_db_instance.main
  - op: cpu_ms
    to: aws_instance.api
""",
    )
    r = route(d, stack_graph)
    writes = [h for h in r.hops if h.operation == "db_write"]
    assert {h.source for h in writes} == set(INSTANCES)
    assert sum(h.per_s_avg for h in writes) == pytest.approx(300)
    # Each instance keeps its own CPU time: no hop carries it, and each gets a third.
    assert not [h for h in r.hops if h.operation == "cpu_ms"]
    for address in INSTANCES:
        assert demand(r, address, Dimension.CPU_MS_PER_S) == pytest.approx(1000)


def test_api_servers_keep_their_own_cpu(stack_graph: StackGraph) -> None:
    d = defs(
        """
  web: {rate: "drivers.users", ops: {api_request: 1, cpu_ms: 30ms}}
""",
        API_ROUTE
        + """
  - op: cpu_ms
    to: aws_instance.api
""",
    )
    r = route(d, stack_graph)
    assert not [h for h in r.hops if h.operation == "cpu_ms"]
    for address in INSTANCES:
        assert demand(r, address, Dimension.CPU_MS_PER_S) == pytest.approx(1000)


def test_miss_to_hop_continues_to_the_servers(stack_graph: StackGraph) -> None:
    d = defs(
        """
  page: {rate: "drivers.users", ops: {object_get: 4}}
""",
        """
  - op: object_get
    to: aws_cloudfront_distribution.media
    miss_ratio: 0.25
    miss_to:
      to: aws_lb.api
      then: {to: aws_instance.api, split: even}
""",
    )
    r = route(d, stack_graph)
    assert demand(r, "aws_cloudfront_distribution.media", "object_get_per_s") == 400
    assert demand(r, "aws_lb.api", "object_get_per_s") == pytest.approx(100)
    for address in INSTANCES:
        assert demand(r, address, "object_get_per_s") == pytest.approx(100 / 3)
    hops = {(h.source, h.target) for h in r.hops}
    assert ("aws_cloudfront_distribution.media", "aws_lb.api") in hops
    assert ("aws_lb.api", "aws_instance.api[1]") in hops


def test_selectors_for_via_and_derived_nodes(stack_graph: StackGraph) -> None:
    d = defs(
        """
  web: {rate: "drivers.users", ops: {api_request: 1, db_write: 1, push_notification: 1}}
""",
        API_ROUTE
        + """
  - op: db_write
    to: {type: aws_db_instance}
    replicate_to: {type: aws_db_instance, derived: standby}
  - op: push_notification
    via: {type: aws_nat_gateway}
    bytes_each: 4KiB
""",
    )
    r = route(d, stack_graph)
    assert demand(r, "aws_db_instance.main", "db_write_per_s") == pytest.approx(100)
    assert demand(r, "aws_db_instance.main#standby", "db_write_per_s") == pytest.approx(100)
    nat = r.demand[("aws_nat_gateway.a", Dimension.NETWORK_BPS)]
    assert nat.per_s_avg == pytest.approx(100 * 4096)


def test_compile_checks_actions_and_usage() -> None:
    with pytest.raises(DefinitionError) as err:
        defs(
            """
  a: {rate: "drivers.users", ops: {object_get: 1}}
""",
            """
  - op: object_get
    actions: [b]
    to: aws_s3_bucket.media
""",
        )
    assert "no action named 'b'" in str(err.value)
    ok = compile_definitions(
        "version: 1\n"
        "usage:\n"
        "  - target: {type: aws_s3_bucket}\n"
        "    figures: {stored_bytes: 2GiB, get_requests_per_month: 5}\n"
    )
    assert ok.usage[0][1] == {"stored_bytes": 2 * 2**30, "get_requests_per_month": 5.0}
    with pytest.raises(DefinitionError) as bad:
        compile_definitions(
            "version: 1\nusage:\n  - target: aws_s3_bucket.media\n"
            "    figures: {stored_bytes: lots}\n"
        )
    assert "usage[0].figures.stored_bytes" in str(bad.value)
