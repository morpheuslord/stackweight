from __future__ import annotations

import textwrap

import pytest

from stackweight.expr import ExprLimits
from stackweight.load.definitions import (
    CompiledDefinitions,
    DefinitionError,
    compile_definitions,
    validate_against_graph,
)
from stackweight.load.schema import Diagnostic

from .conftest import SimpleGraph

BASE = """
version: 1
drivers:
  users: {kind: count, value: 1000}
  msgs: {kind: rate, value: 20, per: users, every: day}
actions:
  send:
    rate: "drivers.msgs * drivers.users"
    ops: {api_request: 1, db_write: 2, bytes_in: 2KiB}
"""


def compile_with(extra: str = "", base: str = BASE) -> CompiledDefinitions:
    return compile_definitions(textwrap.dedent(base) + textwrap.dedent(extra))


def errors_of(text: str) -> list[Diagnostic]:
    with pytest.raises(DefinitionError) as info:
        compile_definitions(textwrap.dedent(text))
    return [d for d in info.value.diagnostics if d.level == "error"]


def test_dating_app_definitions_compile(dating_defs: CompiledDefinitions) -> None:
    assert set(dating_defs.rates) == {"send_message", "upload_image", "view_image"}
    assert dating_defs.amounts["send_message"]["bytes_in"] == 2048
    assert dating_defs.amounts["upload_image"]["bytes_in"] == 500 * 1024
    assert dating_defs.amounts["upload_image"]["cpu_ms"] == 40
    assert dating_defs.amounts["send_message"]["db_write"] == 2
    assert dating_defs.latency_ms == {
        "send_message": 40.0,
        "upload_image": None,
        "view_image": None,
    }
    assert dating_defs.bytes_each == {4: 4096}
    assert dating_defs.rates["send_message"].references == {
        "drivers.messages_per_user",
        "drivers.users",
    }
    assert dating_defs.warnings == []


def test_unknown_driver_reference_is_error() -> None:
    errors = errors_of(BASE.replace('drivers.users"', 'drivers.people"'))
    assert [(e.path, e.message) for e in errors] == [
        ("actions.send.rate", "no driver named 'people'")
    ]


@pytest.mark.parametrize(
    ("rate", "fragment"),
    [
        ("attrs.size * 2", "may only read drivers"),
        ("drivers['users'] * 2", "read drivers by name"),
        ("drivers.users.x * 2", "read drivers by name"),
        ("drivers.users *", ""),
    ],
)
def test_rate_reference_problems(rate: str, fragment: str) -> None:
    errors = errors_of(BASE.replace("drivers.msgs * drivers.users", rate))
    assert errors[0].path == "actions.send.rate"
    assert fragment in errors[0].message


def test_byte_amount_on_count_operation_is_error() -> None:
    errors = errors_of(BASE.replace("api_request: 1", "api_request: 2KiB"))
    assert errors[0].path == "actions.send.ops.api_request"
    assert "cannot be used as a count" in errors[0].message


@pytest.mark.parametrize(
    ("ops", "path", "fragment"),
    [
        ("{bytes_in: 40ms}", "actions.send.ops.bytes_in", "byte operation"),
        ("{cpu_ms: 2KiB}", "actions.send.ops.cpu_ms", "duration operation"),
        ("{api_request: lots}", "actions.send.ops.api_request", "give a number"),
        ("{api_request: -1}", "actions.send.ops.api_request", "zero or more"),
        ("{api_request: .nan}", "actions.send.ops.api_request", "give a number"),
        ("{teleport: 1}", "actions.send.ops.teleport", "unknown operation"),
        ("{'custom:Bad': 1}", "actions.send.ops.custom:Bad", "unknown operation"),
    ],
)
def test_amount_unit_errors(ops: str, path: str, fragment: str) -> None:
    errors = errors_of(BASE.replace("{api_request: 1, db_write: 2, bytes_in: 2KiB}", ops))
    assert errors[0].path == path
    assert fragment in errors[0].message


def test_custom_operation_and_plain_byte_number() -> None:
    defs = compile_with(base=BASE.replace("bytes_in: 2KiB", "bytes_in: 100, 'custom:render': 3"))
    assert defs.amounts["send"]["bytes_in"] == 100
    assert defs.amounts["send"]["custom:render"] == 3


def test_relation_cycle_is_error() -> None:
    errors = errors_of(
        BASE
        + """
relations:
  - op: api_request
    to: "aws_lb.api"
    then: {to: "aws_instance.api[*]"}
  - op: api_request
    to: "aws_instance.api[*]"
    then: {to: "aws_lb.api"}
"""
    )
    assert len(errors) == 1
    assert errors[0].path.startswith("relations[")
    assert "cycle" in errors[0].message
    assert "aws_lb.api" in errors[0].message


def test_miss_chain_back_to_itself_is_cycle() -> None:
    errors = errors_of(
        BASE
        + """
relations:
  - op: api_request
    to: "a.b"
    miss_ratio: 0.1
    miss_to: "a.b"
"""
    )
    assert "cycle" in errors[0].message


def test_unmatched_target_is_warning(dating_defs: CompiledDefinitions, graph: SimpleGraph) -> None:
    diagnostics = validate_against_graph(dating_defs, graph)
    # The standby is added by the catalog's expansion rules, which this plain graph lacks.
    assert [(d.level, d.path) for d in diagnostics] == [("warning", "relations[1].replicate_to")]
    assert "aws_db_instance.main#standby" in diagnostics[0].message


def test_graph_cycle_through_matched_resources(graph: SimpleGraph) -> None:
    defs = compile_with(
        """
relations:
  - op: api_request
    to: "aws_lb.api"
    then: {to: "aws_instance.api"}
  - op: api_request
    to: "aws_instance.api[1]"
    then: {to: {type: aws_lb}}
"""
    )
    diagnostics = validate_against_graph(defs, graph)
    assert [d.level for d in diagnostics] == ["error"]
    assert "targets for api_request form a cycle" in diagnostics[0].message


def test_weights_must_name_matched_targets(graph: SimpleGraph) -> None:
    defs = compile_with(
        """
relations:
  - op: api_request
    to: "aws_lb.api"
    then:
      to: "aws_instance.api[*]"
      split: weighted
      weights: {"aws_instance.api[0]": 2, "aws_instance.api[9]": 1}
"""
    )
    diagnostics = validate_against_graph(defs, graph)
    assert [(d.level, d.path) for d in diagnostics] == [("warning", "relations[0].then.weights")]


def test_expression_over_limits_is_error() -> None:
    long_rate = " + ".join(["drivers.users"] * 30)
    text = textwrap.dedent(BASE).replace("drivers.msgs * drivers.users", long_rate)
    with pytest.raises(DefinitionError) as info:
        compile_definitions(text, ExprLimits(max_source_chars=100))
    assert info.value.diagnostics[0].path == "actions.send.rate"
    assert "limit" in info.value.diagnostics[0].message


def test_rejects_unknown_fields() -> None:
    errors = errors_of(BASE.replace("value: 1000", "value: 1000, colour: red"))
    assert [(e.path, e.message) for e in errors] == [("drivers.users.colour", "unknown field")]


@pytest.mark.parametrize(
    ("text", "path", "fragment"),
    [
        ("version: 2\n", "version", ""),
        ("drivers: {}\n", "version", "required"),
        ("- 1\n", "", "mapping"),
        ("version: [1\n", "", ""),
        (BASE.replace("per: users, every: day", "per: users"), "drivers.msgs", "every"),
        (BASE.replace("value: 1000", "value: 1, every: day"), "drivers.users", "per"),
        (BASE.replace("per: users", "per: msgs"), "drivers.msgs.per", "count driver"),
        (BASE.replace("per: users", "per: nobody"), "drivers.msgs.per", "no driver"),
        (
            BASE.replace("users", "Users").replace("Users: {", "Users: {"),
            "drivers.Users",
            "lower case",
        ),
    ],
)
def test_shape_errors(text: str, path: str, fragment: str) -> None:
    errors = errors_of(text)
    assert errors[0].path == path
    assert fragment in errors[0].message


def test_relation_shape_errors() -> None:
    cases = {
        "  - op: api_request\n    split: even\n": "needs 'to', 'via'",
        "  - op: api_request\n    to: a.b\n    miss_ratio: 0.5\n": "go together",
        "  - op: api_request\n    to: a.b\n    split: weighted\n": "needs 'weights'",
        "  - op: api_request\n    to: a.b\n    weights: {a.b: 1}\n": "only used with split",
        "  - op: api_request\n    via: a.b\n    then: {to: c.d}\n": "need 'to'",
    }
    for relation, fragment in cases.items():
        errors = errors_of(BASE + "relations:\n" + relation)
        assert fragment in errors[0].message, relation


def test_relation_checks() -> None:
    errors = errors_of(
        BASE
        + """
relations:
  - {op: warp, to: a.b}
  - {op: api_request, to: a.b, bytes_each: 4KiB}
  - {op: bytes_in, via: a.b, bytes_each: 4KiB}
  - {op: api_request, via: a.b, bytes_each: 4ms}
  - {op: cache_read, to: a.b, consistency: strong}
  - {op: db_write, to: a.b, consistency: strong}
  - {op: db_read, to: a.b, consistency: strong, bytes_each: 6KiB}
"""
    )
    assert [(e.path, e.message.split(";")[0]) for e in errors] == [
        ("relations[0].op", "unknown operation 'warp'"),
        ("relations[2].bytes_each", "bytes_in already carries bytes"),
        ("relations[3].bytes_each", "bytes_each is a byte operation"),
        ("relations[4].consistency", "consistency is for db_read and db_write"),
        ("relations[5].consistency", "a write's consistency is 'transactional' or unset"),
    ]


def test_warnings_for_unused_op_and_missing_latency() -> None:
    defs = compile_with(
        """
  hold:
    rate: "drivers.users"
    ops: {memory_mb: 64}
relations:
  - {op: object_get, to: a.b, via: [c.d, e.f]}
"""
    )
    assert [(d.level, d.path) for d in defs.warnings] == [
        ("warning", "actions.hold.latency_ms"),
        ("warning", "relations[0].op"),
    ]


def test_bad_latency_is_error() -> None:
    errors = errors_of(BASE + "    latency_ms: 2KiB\n")
    assert errors[0].path == "actions.send.latency_ms"


def test_peak_factor_driver_must_be_count() -> None:
    peak = "drivers:\n  peak_factor: {kind: rate, value: 3, every: second}\n"
    errors = errors_of(BASE.replace("drivers:\n", peak))
    assert errors[0].path == "drivers.peak_factor"


def test_definition_error_summary() -> None:
    error = DefinitionError(
        [
            Diagnostic(level="warning", path="b", message="w"),
            Diagnostic(level="error", path="a", message="e"),
            Diagnostic(level="error", path="c", message="e2"),
        ]
    )
    assert str(error) == "a: e (and 2 more)"
    assert str(DefinitionError([])) == "invalid definitions"


def test_non_finite_driver_value_rejected() -> None:
    errors = errors_of(BASE.replace("value: 1000", "value: .inf"))
    assert errors[0].path == "drivers.users.value"


def test_replicas_and_vias_as_lists(graph: SimpleGraph) -> None:
    defs = compile_with(
        """
relations:
  - op: db_write
    to: aws_db_instance.main
    replicate_to: [aws_db_instance.main, aws_db_instance.replica]
    via: [aws_nat_gateway.a]
"""
    )
    relation = defs.doc.relations[0]
    assert relation.replicas() == ["aws_db_instance.main", "aws_db_instance.replica"]
    assert relation.vias() == ["aws_nat_gateway.a"]
    paths = [d.path for d in validate_against_graph(defs, graph)]
    assert paths == ["relations[0].replicate_to[1]"]


def test_bad_action_name() -> None:
    errors = errors_of(BASE.replace("  send:\n", "  Send:\n"))
    assert errors[0].path == "actions.Send"


def test_viewers_are_shares_of_known_geographies() -> None:
    defs = compile_with("viewers: {india: 0.25, europe: 0.75}\n")
    assert defs.doc.viewers == {"india": 0.25, "europe": 0.75}
    errors = errors_of(BASE + "viewers: {india: 0.25}\n")
    assert errors[0].path == "viewers"
    assert "add up to 1" in errors[0].message
