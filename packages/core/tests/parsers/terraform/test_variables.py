import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from stackweight.models.values import Source, Unknown
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.evaluator import TerraformEvaluator
from stackweight.parsers.terraform.functions import default_registry
from stackweight.parsers.terraform.loader import load_module
from stackweight.parsers.terraform.scope import Scope
from stackweight.parsers.terraform.variables import (
    resolve_variables,
    unknown_record_for,
    variable_unknown_records,
)

EV = TerraformEvaluator(default_registry(Path("/x"), datetime(2026, 1, 1, tzinfo=UTC)))

LEVELS = [
    "default",
    "terraform.tfvars",
    "terraform.tfvars.json",
    "a.auto.tfvars",
    "b.auto.tfvars.json",
    "var_file",
    "override",
]


def _stack(tmp_path: Path, upto: int) -> tuple[Path, ParseOptions]:
    (tmp_path / "main.tf").write_text('variable "env" {\n  default = "default"\n}\n')
    files = {
        "terraform.tfvars": 'env = "terraform.tfvars"\n',
        "terraform.tfvars.json": json.dumps({"env": "terraform.tfvars.json"}),
        "a.auto.tfvars": 'env = "a.auto.tfvars"\n',
        "b.auto.tfvars.json": json.dumps({"env": "b.auto.tfvars.json"}),
    }
    for level in LEVELS[1 : upto + 1]:
        if level in files:
            (tmp_path / level).write_text(files[level])
    options = ParseOptions()
    if upto >= LEVELS.index("var_file"):
        (tmp_path / "extra.tfvars").write_text('env = "var_file"\n')
        options.var_files.append(Path("extra.tfvars"))
    if upto >= LEVELS.index("override"):
        options.var_overrides["env"] = "override"
    return tmp_path, options


@pytest.mark.parametrize("upto", range(len(LEVELS)))
def test_precedence_order(tmp_path, upto):
    root, options = _stack(tmp_path, upto)
    values = resolve_variables(load_module(root, root), root, options, EV)
    assert values["env"].value == LEVELS[upto]
    expected = {0: Source.DEFAULT, len(LEVELS) - 1: Source.OVERRIDE}.get(upto, Source.VARIABLE)
    assert values["env"].source is expected


def test_origin_points_at_the_winning_file(tmp_path):
    root, options = _stack(tmp_path, 3)
    values = resolve_variables(load_module(root, root), root, options, EV)
    assert values["env"].origin.file == "a.auto.tfvars"
    root2 = tmp_path / "d"
    root2.mkdir()
    (root2 / "main.tf").write_text('\nvariable "x" {\n  default = 1\n}\n')
    values = resolve_variables(load_module(root2, tmp_path), tmp_path, ParseOptions(), EV)
    assert values["x"].origin.file == "d/main.tf" and values["x"].origin.line == 2


def test_auto_tfvars_lexical_order(tmp_path):
    (tmp_path / "main.tf").write_text('variable "n" {}\n')
    (tmp_path / "b.auto.tfvars").write_text("n = 2\n")
    (tmp_path / "a.auto.tfvars").write_text("n = 1\n")
    (tmp_path / "c.auto.tfvars.json").write_text('{"n": 3}')
    values = resolve_variables(load_module(tmp_path, tmp_path), tmp_path, ParseOptions(), EV)
    assert values["n"].value == 3


def test_missing_value_is_fillable_unknown(tmp_path):
    (tmp_path / "main.tf").write_text('variable "instance_count" {\n  type = number\n}\n')
    values = resolve_variables(load_module(tmp_path, tmp_path), tmp_path, ParseOptions(), EV)
    assert values["instance_count"].is_unknown
    assert values["instance_count"].reason == "variable has no value: instance_count"
    records = variable_unknown_records(values)
    assert len(records) == 1
    record = records[0]
    assert record.fillable and record.variable == "instance_count" and record.address is None


def test_override_source_is_override(tmp_path):
    (tmp_path / "main.tf").write_text('variable "n" {}\n')
    options = ParseOptions(var_overrides={"n": 5})
    values = resolve_variables(load_module(tmp_path, tmp_path), tmp_path, options, EV)
    assert values["n"].value == 5 and values["n"].source is Source.OVERRIDE


def test_type_constraint_default_object_merges(tmp_path):
    (tmp_path / "main.tf").write_text(
        'variable "db" {\n'
        "  type = object({\n"
        "    engine = string\n"
        '    size   = optional(string, "db.t3.micro")\n'
        "    multi_az = optional(bool)\n"
        "    tags = optional(map(string), {})\n"
        "    ports = list(number)\n"
        "  })\n"
        "}\n"
    )
    (tmp_path / "terraform.tfvars").write_text(
        'db = {\n  engine = "postgres"\n  ports = ["5432"]\n}\n'
    )
    values = resolve_variables(load_module(tmp_path, tmp_path), tmp_path, ParseOptions(), EV)
    assert values["db"].value == {
        "engine": "postgres",
        "size": "db.t3.micro",
        "multi_az": None,
        "tags": {},
        "ports": [5432],
    }


@pytest.mark.parametrize(
    "type_expr,value,expected",
    [
        ("string", 5, "5"),
        ("number", '"7"', 7),
        ("bool", '"true"', True),
        ("any", "[1]", [1]),
        ("set(string)", '["b", "a", "b"]', ["a", "b"]),
        ("map(number)", '{a = "1"}', {"a": 1}),
        ("tuple([string, number])", '[1, "2"]', ["1", 2]),
        ("list(object({a = optional(number, 3)}))", "[{}]", [{"a": 3}]),
        ("map(string)", "null", None),
    ],
)
def test_type_conversion(tmp_path, type_expr, value, expected):
    (tmp_path / "main.tf").write_text(f'variable "v" {{\n  type = {type_expr}\n}}\n')
    (tmp_path / "terraform.tfvars").write_text(f"v = {value}\n")
    values = resolve_variables(load_module(tmp_path, tmp_path), tmp_path, ParseOptions(), EV)
    assert values["v"].value == expected


@pytest.mark.parametrize(
    "type_expr,value",
    [
        ("number", '"x"'),
        ("list(string)", '"x"'),
        ("object({a = string})", "{}"),
        ("weird(1)", "1"),
        ("tuple([string])", "[1, 2]"),
    ],
)
def test_type_mismatch_is_unknown(tmp_path, type_expr, value):
    (tmp_path / "main.tf").write_text(f'variable "v" {{\n  type = {type_expr}\n}}\n')
    (tmp_path / "terraform.tfvars").write_text(f"v = {value}\n")
    values = resolve_variables(load_module(tmp_path, tmp_path), tmp_path, ParseOptions(), EV)
    assert values["v"].is_unknown
    assert values["v"].reason.startswith("variable v: ")


def test_bad_tfvars_file_is_skipped(tmp_path):
    (tmp_path / "main.tf").write_text('variable "n" {\n  default = 1\n}\n')
    (tmp_path / "terraform.tfvars").write_text("n = \n")
    (tmp_path / "x.auto.tfvars.json").write_text("{nope")
    values = resolve_variables(load_module(tmp_path, tmp_path), tmp_path, ParseOptions(), EV)
    assert values["n"].value == 1


def test_missing_var_file_is_skipped(tmp_path):
    (tmp_path / "main.tf").write_text('variable "n" {\n  default = 1\n}\n')
    options = ParseOptions(var_files=[tmp_path / "nope.tfvars"])
    values = resolve_variables(load_module(tmp_path, tmp_path), tmp_path, options, EV)
    assert values["n"].value == 1


def test_undeclared_values_ignored(tmp_path):
    (tmp_path / "main.tf").write_text('variable "n" {\n  default = 1\n}\n')
    (tmp_path / "terraform.tfvars").write_text("other = 2\n")
    values = resolve_variables(load_module(tmp_path, tmp_path), tmp_path, ParseOptions(), EV)
    assert set(values) == {"n"}


def test_unknown_record_names_bare_variable():
    detail = EV.evaluate_detailed("var.size", Scope())
    record = unknown_record_for("aws_instance.a", "instance_type", "var.size", detail)
    assert record.variable == "size"
    assert record.depends_on_vars == ["size"]
    assert record.fillable
    assert record.reason == "variable has no value: size"


def test_unknown_record_lists_depends_on_vars():
    expr = 'var.size == "" ? local.default_size : "${var.family}.${var.size}"'
    detail = EV.evaluate_detailed(expr, Scope(var={"family": "t3"}))
    assert isinstance(detail.value, Unknown)
    record = unknown_record_for("aws_instance.a", "instance_type", expr, detail)
    assert record.variable is None
    assert record.depends_on_vars == ["family", "size"]


def test_unknown_record_not_fillable_for_computed():
    scope = Scope(resources={"aws_vpc": {}})
    detail = EV.evaluate_detailed("aws_vpc.main.id", scope)
    record = unknown_record_for("aws_subnet.a", "vpc_id", "aws_vpc.main.id", detail)
    assert not record.fillable and record.depends_on_vars == []
