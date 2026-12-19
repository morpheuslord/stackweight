from datetime import UTC, datetime
from pathlib import Path

import pytest

from stackweight.models.values import Unknown
from stackweight.parsers.terraform.evaluator import TerraformEvaluator
from stackweight.parsers.terraform.functions import default_registry
from stackweight.parsers.terraform.hclvalues import (
    Assumed,
    EvalError,
    equal,
    find_unknown,
    format_number,
    to_bool,
    to_json_value,
    to_number,
    to_string,
    type_name,
)
from stackweight.parsers.terraform.references import Reference, find_references
from stackweight.parsers.terraform.scope import Scope
from stackweight.parsers.terraform.syntax import GetAttr, Literal, Name, Template


@pytest.mark.parametrize(
    "value,expected", [("3", 3), ("2.5", 2.5), ("1e2", 100), (4, 4), (1.0, 1.0)]
)
def test_to_number(value, expected):
    assert to_number(value) == expected


@pytest.mark.parametrize("value", [True, None, "x", [1], {"a": 1}])
def test_to_number_rejects(value):
    with pytest.raises(EvalError):
        to_number(value)


def test_to_bool_and_string():
    assert to_bool("true") is True and to_bool("false") is False
    with pytest.raises(EvalError):
        to_bool(1)
    assert to_string(True) == "true" and to_string(False) == "false"
    assert to_string(2.0) == "2" and to_string(0.25) == "0.25"
    for bad in (None, [1], {"a": 1}):
        with pytest.raises(EvalError):
            to_string(bad)
    assert format_number(3) == "3"


def test_type_name_and_equal():
    names = [type_name(v) for v in (None, True, 1, "s", [], {}, Unknown.of("x"))]
    assert names == ["null", "bool", "number", "string", "tuple", "object", "unknown"]
    assert equal([1, 2], [1, 2]) and not equal([1], {"a": 1}) and equal(1, 1.0)


def test_find_unknown_and_json():
    a, b = Unknown.of("a"), Unknown.of("b")
    assert find_unknown({"x": [a], "y": b}) == a.merge(b)
    assert find_unknown([1, {"z": 2}]) is None
    assert to_json_value({"x": [a, Assumed(Assumed(3, "r"), "r")]}) == {"x": [None, 3]}


def test_reference_index_and_splat():
    refs = find_references("aws_subnet.private[count.index].id")
    assert refs[0].key == "aws_subnet.private"
    assert refs[0].index == GetAttr(Name("count"), "index")
    splat = find_references("aws_instance.api[*].id")
    assert splat == [Reference("aws_instance.api", splat=True)]
    data = find_references("data.aws_ami.x[0].id")
    assert data == [Reference("data.aws_ami.x", index=Literal(0))]


def test_reference_walks_every_node_kind():
    expr = (
        '-a.x + !b.y ? {k = c.z} : [d.w, "${e.v}", f(g.u), (h.t)[*].s, '
        '"%{ if i.r }x%{ endif }%{ for q in j.p }${q}%{ endfor }"]'
    )
    keys = {r.key for r in find_references(expr)}
    assert keys == {"a.x", "b.y", "c.z", "d.w", "e.v", "g.u", "h.t", "i.r", "j.p"}


def test_reference_index_resolves_key():
    ref = find_references('aws_subnet.private["a"].id')[0]
    assert ref.index == Template(("a",))


def _ev(root: Path) -> TerraformEvaluator:
    return TerraformEvaluator(default_registry(root, datetime(2026, 1, 1, tzinfo=UTC)))


def test_file_functions_stay_in_sandbox(tmp_path):
    (tmp_path / "mod").mkdir()
    (tmp_path / "mod" / "user_data.sh").write_text("echo ${name} %{ if on }on%{ endif } \\n")
    (tmp_path / "bin").write_bytes(b"\xff\xfe")
    ev = _ev(tmp_path)
    scope = Scope(path={"module": "mod", "root": ".", "cwd": "mod"})
    assert ev.evaluate('file("user_data.sh")', scope).startswith("echo ${name}")
    assert ev.evaluate('fileexists("user_data.sh")', scope) is True
    assert ev.evaluate('fileexists("nope")', scope) is False
    out = ev.evaluate('templatefile("user_data.sh", {name = "api", on = true})', scope)
    assert out == "echo api on \\n"
    assert ev.evaluate('file("../../etc/passwd")', scope) == Unknown.of("path outside stack")
    assert ev.evaluate('fileexists("/etc/passwd")', scope) == Unknown.of("path outside stack")
    assert ev.evaluate('file("missing.txt")', scope) == Unknown.of(
        "file not included in stack: missing.txt"
    )
    assert ev.evaluate('file("../bin")', scope) == Unknown.of("file is not UTF-8 text: ../bin")
    assert isinstance(ev.evaluate("file(1)", scope), Unknown)
    assert isinstance(ev.evaluate('templatefile("user_data.sh", 1)', scope), Unknown)
    assert isinstance(ev.evaluate("file(var.nope)", scope), Unknown)


def test_file_symlink_outside_root_rejected(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    root = tmp_path / "stack"
    root.mkdir()
    (root / "link.txt").symlink_to(outside)
    scope = Scope(path={"module": "."})
    assert _ev(root).evaluate('file("link.txt")', scope) == Unknown.of("path outside stack")


def test_misc_evaluator_paths():
    ev = _ev(Path("/x"))
    scope = Scope(var={"o": {"a": 1}}, self_value={"id": "i-1"})
    assert ev.evaluate("self.id", scope) == "i-1"
    assert ev.evaluate("self", scope) == {"id": "i-1"}
    assert isinstance(ev.evaluate("var", scope), Unknown)
    assert ev.evaluate("aws_vpc", Scope(resources={"aws_vpc": {"a": 1}})) == {"a": 1}
    assert ev.evaluate("module.m", scope) == Unknown.of("module output not available: module.m")
    assert ev.evaluate("local.l", scope) == Unknown.of("local value has no value: l")
    assert ev.evaluate("data.aws_ami.x.id", scope) == Unknown.of(
        "reference to undeclared data source: data.aws_ami.x"
    )
    assert ev.evaluate(object(), scope) == Unknown.of("unsupported value of type object")
    assert ev.evaluate({"${var.nope}": 1}, scope) == Unknown.of("variable has no value: nope")
    assert isinstance(ev.evaluate({"${var.o}": 1}, scope), Unknown)
    assert ev.evaluate("5.5 % 2", scope) == 1.5
    assert ev.evaluate("var.o[*]", scope) == [{"a": 1}]
    assert isinstance(ev.evaluate('"a"[0]', scope), Unknown)
    assert isinstance(ev.evaluate("var.o.a.b", scope), Unknown)
    assert ev.evaluate("uuid()", scope) == "00000000-0000-0000-0000-000000000000"
    detail = ev.evaluate_detailed("timestamp()", scope)
    assert detail.value == "2026-01-01T00:00:00Z"
    assert detail.assumptions == {"timestamp() is taken as the scan time"}
    assert isinstance(ev.evaluate("uuid(1)", scope), Unknown)
    assert isinstance(ev.evaluate("min()", scope), Unknown)
    assert isinstance(ev.evaluate("max()", scope), Unknown)
