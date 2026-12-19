"""Hostile input: every limit turns into an unknown value or a warning, never a hang or crash."""

import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from stackweight.models.values import Unknown
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.evaluator import TerraformEvaluator
from stackweight.parsers.terraform.functions import default_registry
from stackweight.parsers.terraform.parser import TerraformParser
from stackweight.parsers.terraform.scope import Scope

EV = TerraformEvaluator(default_registry(Path("/x"), datetime(2026, 1, 1, tzinfo=UTC)))


@pytest.mark.parametrize(
    "expr,reason",
    [
        ('regex("(a|aa)+$", "${join("", [for i in range(40) : "a"])}b")', "took too long"),
        ('regexall("(a|aa)+$", "${join("", [for i in range(40) : "a"])}b")', "took too long"),
        ('replace("${join("", [for i in range(40) : "a"])}b", "/(a|aa)+$/", "x")', "took too long"),
        ('format("%999999999d", 1)', "may not exceed"),
        ('indent(99999999, "a\\nb")', "between 0 and"),
        ("setproduct(range(1000), range(1000))", "combinations"),
        ("[" * 5000 + "]" * 5000, "nested too deeply"),
    ],
)
def test_limits_become_unknown(expr, reason):
    started = time.monotonic()
    out = EV.evaluate(expr, Scope())
    assert time.monotonic() - started < 10
    assert isinstance(out, Unknown)
    assert any(reason in r for r in out.reasons), out.reasons


def test_huge_count_is_placeholder(tmp_path):
    (tmp_path / "main.tf").write_text(
        'provider "aws" {\n  region = "us-east-1"\n}\n'
        'resource "aws_sqs_queue" "q" {\n  count = 1000000\n  name = "q"\n}\n'
        'resource "aws_sqs_queue" "m" {\n  for_each = toset([for i in range(1024) : tostring(i)])\n'
        "  name = each.key\n}\n"
    )
    stack = TerraformParser().parse(tmp_path, ParseOptions())
    queue = stack.resource("aws_sqs_queue.q[*]")
    assert queue.address.endswith("[*]")
    record = next(u for u in stack.unknowns if u.address == "aws_sqs_queue.q[*]")
    assert "over the limit" in record.reason
    assert len([r for r in stack.resources if r.address.startswith("aws_sqs_queue.m[")]) == 1024


def test_deeply_nested_file_is_a_warning(tmp_path):
    (tmp_path / "deep.tf").write_text("locals {\n  x = " + "[" * 20000 + "]" * 20000 + "\n}\n")
    (tmp_path / "ok.tf").write_text('variable "a" {\n  default = 1\n}\n')
    stack = TerraformParser().parse(tmp_path, ParseOptions())
    assert [w.code for w in stack.warnings] == ["hcl_syntax"]
