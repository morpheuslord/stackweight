"""The ``request`` part of an action: checks, expansion and routing."""

from __future__ import annotations

import pytest
from support.estimating import resource

from stackweight.graph.build import StackGraph
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.load.drivers import LoadInputs, action_rates, resolve_drivers
from stackweight.load.routing import Router, RoutingResult
from stackweight.load.schema import DefinitionError
from stackweight.load.trace import TraceStore
from stackweight.load.walk import EXTERNAL
from stackweight.models.resource import Resource

LB = resource("aws_lb.api", zone=None)
API = resource("aws_instance.api", zone="us-east-1a")
FN = resource("aws_lambda_function.fn")
DB = resource("aws_db_instance.db", zone="us-east-1b")
NAT = resource("aws_nat_gateway.nat", zone="us-east-1a")
R2 = resource("cloudflare_r2_bucket.media", provider="cloudflare", region="global")


def _defs(request: str, extra: str = "") -> CompiledDefinitions:
    return compile_definitions(
        "version: 1\n"
        "drivers: {users: {kind: count, value: 10}}\n"
        "actions:\n"
        f'  view: {{rate: "drivers.users", {extra} request: {request}}}\n'
        "relations: []\n"
    )


def _route(
    defs: CompiledDefinitions, *items: Resource, gateways: dict[str, list[str]] | None = None
) -> RoutingResult:
    graph = StackGraph(resources={r.address: r for r in items}, edges=[], gateways=gateways or {})
    trace = TraceStore()
    rates = action_rates(defs, resolve_drivers(defs, LoadInputs(), trace), trace)
    return Router().route(defs, rates, graph, frozenset(), 1.0, trace)


def _flows(routed: RoutingResult) -> dict[tuple[str, str, str | None], float]:
    month = 730 * 3600
    return {(f.source, f.target, f.via): round(f.bytes_per_month / month) for f in routed.flows}


def test_a_request_goes_in_through_its_path_and_back() -> None:
    d = _defs(
        "{path: [aws_lb.api], at: aws_instance.api, body: 1KB, reply: 8KB, memory: 64MiB,"
        " steps: [{do: compute, time: 5ms}]}"
    )
    assert d.amounts["view"] == {
        "api_request": 1,
        "bytes_in": 1000,
        "bytes_out": 8000,
        "memory_mb": 64,
        "cpu_ms": 5,
    }
    assert d.latency_ms["view"] == 5
    routed = _route(d, LB, API)
    assert routed.demand["aws_instance.api", "api_request_per_s"].per_s_avg == 10
    assert routed.demand["aws_instance.api", "cpu_ms_per_s"].per_s_avg == 50
    # One request holds 64 MiB for 5 ms: 10 a second need 3.2 MiB at once.
    assert routed.demand["aws_instance.api", "memory_mb"].per_s_avg == pytest.approx(3.2)
    flows = _flows(routed)
    assert flows[EXTERNAL, "aws_lb.api", None] == 10_000
    assert flows["aws_lb.api", EXTERNAL, None] == 80_000


def test_steps_of_one_kind_add_up_and_keep_their_own_size_and_target() -> None:
    d = _defs(
        "{at: aws_instance.api, steps: ["
        "{do: db_read, to: aws_db_instance.db, send: 100, receive: 4KB, times: 2},"
        "{do: db_read, to: aws_db_instance.db, send: 100, receive: 1KB, share: 0.5}]}"
    )
    assert d.amounts["view"]["db_read"] == 2.5
    routed = _route(d, API, DB)
    assert routed.demand["aws_db_instance.db", "db_read_per_s"].per_s_avg == 25
    flows = _flows(routed)
    assert flows["aws_instance.api", "aws_db_instance.db", None] == 25 * 100
    assert flows["aws_db_instance.db", "aws_instance.api", None] == 20 * 4000 + 5 * 1000


def test_a_function_is_invoked_and_billed_while_it_waits() -> None:
    d = _defs(
        "{at: aws_lambda_function.fn, steps: ["
        "{do: compute, time: 10ms}, {do: db_read, to: aws_db_instance.db, wait: 40ms}]}"
    )
    assert d.amounts["view"]["function_invocation"] == 1
    routed = _route(d, FN, DB)
    assert routed.call_ms["aws_lambda_function.fn", "function_invocation"] == 10 * 50


def test_a_called_function_runs_for_the_time_the_step_waits() -> None:
    d = _defs(
        "{at: aws_instance.api, steps: ["
        "{do: function, to: aws_lambda_function.fn, wait: 300ms},"
        "{do: compute, time: 1ms}]}"
    )
    routed = _route(d, API, FN)
    assert routed.call_ms["aws_lambda_function.fn", "function_invocation"] == 10 * 300


@pytest.mark.parametrize(
    ("steps", "handler_ms"),
    [
        ("{do: compute, time: 5ms}, {do: compute, time: 7ms, share: 0.5}", 8.5),
        (
            "{do: db_read, to: aws_db_instance.db, wait: 30ms},"
            "{do: db_read, to: aws_db_instance.db, wait: 50ms, alongside: true},"
            "{do: compute, time: 5ms}",
            55,
        ),
        ("{do: db_read, to: aws_db_instance.db, times: 3}", 15),
    ],
    ids=["share", "alongside", "assumed wait"],
)
def test_the_handler_time_is_the_sum_of_what_it_waits_for(steps: str, handler_ms: float) -> None:
    d = _defs(f"{{at: aws_instance.api, steps: [{steps}]}}")
    assert d.latency_ms["view"] == pytest.approx(handler_ms)


def test_a_latency_given_for_the_action_stays() -> None:
    d = _defs("{at: aws_instance.api, steps: [{do: compute, time: 5ms}]}", "latency_ms: 90ms,")
    assert d.latency_ms["view"] == 90


def test_a_scan_reads_where_the_data_is_and_sends_back_the_answer() -> None:
    d = _defs(
        "{at: aws_instance.api, steps: ["
        "{do: scan, to: aws_db_instance.db, scan: 1GB, send: 1KB, receive: 2KB}]}"
    )
    routed = _route(d, API, DB)
    assert routed.demand["aws_db_instance.db", "scan_bytes_per_s"].per_s_avg == 10e9
    assert routed.demand["aws_db_instance.db", "service_call_per_s"].per_s_avg == 10
    flows = _flows(routed)
    assert flows["aws_db_instance.db", "aws_instance.api", None] == 20_000


def test_calls_to_another_platform_leave_through_the_nat_gateway() -> None:
    d = _defs(
        "{at: aws_instance.api, steps: ["
        "{do: object_put, to: cloudflare_r2_bucket.media, send: 1MB, receive: 0}]}"
    )
    nat = "aws_nat_gateway.nat"
    routed = _route(d, API, NAT, R2, gateways={"aws_instance.api": [nat]})
    assert _flows(routed) == {("aws_instance.api", "cloudflare_r2_bucket.media", nat): 10_000_000}
    assert routed.demand[nat, "network_bps"].per_s_avg == 10e6
    without = _route(d, API, NAT, R2)
    assert _flows(without) == {("aws_instance.api", "cloudflare_r2_bucket.media", None): 10_000_000}


@pytest.mark.parametrize(
    ("request_", "message"),
    [
        ("{at: a.b, steps: [{do: compute}]}", "needs 'time'"),
        ("{at: a.b, steps: [{do: compute, time: 1ms, send: 1KB}]}", "takes 'time'"),
        ("{at: a.b, steps: [{do: db_read}]}", "needs 'to'"),
        ("{at: a.b, steps: [{do: db_read, to: c.d, time: 1ms}]}", "use 'wait'"),
        ("{at: a.b, steps: [{do: scan, to: c.d}]}", "a scan step needs it"),
        ("{at: a.b, steps: [{do: db_read, to: c.d, scan: 1GB}]}", "a scan step needs it"),
        ("{at: a.b, steps: [{do: call, to: service.nope}]}", "no service named 'nope'"),
        ("{steps: [{do: compute, time: 1ms}]}", "at"),
        ("{at: a.b, steps: []}", "at least 1"),
    ],
)
def test_a_request_that_makes_no_sense_is_refused(request_: str, message: str) -> None:
    with pytest.raises(DefinitionError) as caught:
        _defs(request_)
    assert any(message in d.message for d in caught.value.diagnostics), caught.value.diagnostics


def test_an_operation_is_given_once() -> None:
    with pytest.raises(DefinitionError) as caught:
        _defs("{at: a.b, steps: [{do: compute, time: 1ms}]}", "ops: {cpu_ms: 3},")
    assert [d.path for d in caught.value.diagnostics] == ["actions.view.ops.cpu_ms"]


def test_an_object_step_without_a_size_is_pointed_out() -> None:
    d = _defs("{at: a.b, steps: [{do: object_get, to: c.d}]}")
    assert [w.path for w in d.warnings] == ["actions.view.request.steps[0]"]
