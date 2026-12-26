from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from stackweight.models.values import Unknown
from stackweight.parsers.terraform.evaluator import TerraformEvaluator
from stackweight.parsers.terraform.functions import default_registry
from stackweight.parsers.terraform.scope import Scope

CASES_FILE = Path(__file__).with_name("function_cases.yaml")
CASES = yaml.safe_load(CASES_FILE.read_text(encoding="utf-8"))
SCAN_TIME = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

# The function subset from the design, Part 1 section 6.2.
SPEC_FUNCTIONS = [
    "abs",
    "ceil",
    "floor",
    "max",
    "min",
    "parseint",
    "pow",
    "signum",
    "chomp",
    "format",
    "formatlist",
    "indent",
    "join",
    "lower",
    "upper",
    "regex",
    "regexall",
    "basename",
    "dirname",
    "replace",
    "split",
    "strrev",
    "substr",
    "title",
    "trim",
    "trimprefix",
    "trimsuffix",
    "trimspace",
    "alltrue",
    "anytrue",
    "chunklist",
    "coalesce",
    "coalescelist",
    "compact",
    "concat",
    "contains",
    "distinct",
    "element",
    "flatten",
    "index",
    "keys",
    "length",
    "lookup",
    "matchkeys",
    "merge",
    "one",
    "range",
    "reverse",
    "setintersection",
    "setproduct",
    "setsubtract",
    "setunion",
    "slice",
    "sort",
    "sum",
    "transpose",
    "values",
    "zipmap",
    "base64decode",
    "base64encode",
    "csvdecode",
    "jsondecode",
    "jsonencode",
    "urlencode",
    "yamldecode",
    "yamlencode",
    "can",
    "try",
    "tobool",
    "tolist",
    "tomap",
    "tonumber",
    "toset",
    "tostring",
    "type",
    "cidrhost",
    "cidrnetmask",
    "cidrsubnet",
    "cidrsubnets",
    "file",
    "fileexists",
    "templatefile",
    "md5",
    "sha1",
    "sha256",
    "uuid",
    "timestamp",
    "startswith",
    "endswith",
    "strcontains",
]


def _all_cases():
    for name, spec in CASES["functions"].items():
        for i, case in enumerate(spec["cases"]):
            yield pytest.param(name, case, id=f"{name}-{i}")


def test_every_spec_function_has_two_cases():
    assert sorted(CASES["functions"]) == sorted(SPEC_FUNCTIONS)
    for name, spec in CASES["functions"].items():
        assert len(spec["cases"]) >= 2, name


def test_registry_supports_every_spec_function(tmp_path):
    names = default_registry(tmp_path, SCAN_TIME).names()
    assert set(SPEC_FUNCTIONS) <= names


@pytest.mark.parametrize("name,case", list(_all_cases()))
def test_function_case(name, case, tmp_path):
    for rel, text in case.get("files", {}).items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    (tmp_path / "mod").mkdir(exist_ok=True)
    ev = TerraformEvaluator(default_registry(tmp_path, SCAN_TIME))
    scope = Scope(path={"module": "mod", "root": ".", "cwd": "."})
    detail = ev.evaluate_detailed(case["expr"], scope)
    if case.get("error"):
        assert isinstance(detail.value, Unknown), detail.value
    elif "unknown" in case:
        assert detail.value == Unknown.of(case["unknown"])
    else:
        assert detail.value == case["result"]
        same_type = type(detail.value) is type(case["result"])
        assert same_type or isinstance(case["result"], float | list)  # a set is a list here
    assert bool(detail.assumptions) is bool(case.get("assumed"))


def test_file_outside_root_is_unknown(tmp_path):
    ev = TerraformEvaluator(default_registry(tmp_path, SCAN_TIME))
    out = ev.evaluate('file("../outside.txt")', Scope(path={"module": "."}))
    assert out == Unknown.of("path outside stack")


def test_unsupported_function_is_unknown(tmp_path):
    ev = TerraformEvaluator(default_registry(tmp_path, SCAN_TIME))
    assert ev.evaluate("plantimestamp()", Scope()) == Unknown.of(
        "function not supported: plantimestamp"
    )


def test_uuid_and_timestamp_marked_assumed(tmp_path):
    ev = TerraformEvaluator(default_registry(tmp_path, SCAN_TIME))
    for expr in ("uuid()", "timestamp()", '"id-${uuid()}"'):
        assert ev.evaluate_detailed(expr, Scope()).assumptions, expr


def test_unknown_argument_short_circuits(tmp_path):
    ev = TerraformEvaluator(default_registry(tmp_path, SCAN_TIME))
    assert isinstance(ev.evaluate("length(var.missing)", Scope()), Unknown)
    assert ev.evaluate("length([var.missing, 1])", Scope()) == 2


def test_yamldecode_alias_limit(tmp_path):
    ev = TerraformEvaluator(default_registry(tmp_path, SCAN_TIME))
    refs = ", ".join(["*a"] * 1001)
    out = ev.evaluate(f'yamldecode("x: &a [1]\\ny: [{refs}]")', Scope())
    assert isinstance(out, Unknown)
    assert any("alias" in r for r in out.reasons)


def test_format_rejects_missing_argument(tmp_path):
    ev = TerraformEvaluator(default_registry(tmp_path, SCAN_TIME))
    assert isinstance(ev.evaluate('format("%s %s", "a")', Scope()), Unknown)
    assert isinstance(ev.evaluate('format("%y", 1)', Scope()), Unknown)
