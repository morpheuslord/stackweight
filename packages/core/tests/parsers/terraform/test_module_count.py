"""What is said of a module call: how often, when nobody knows, and arguments nobody takes."""

from __future__ import annotations

from pathlib import Path

import pytest

from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

QUEUE = 'resource "aws_sqs_queue" "q" {\n  name = "q"\n}\n'


def parse(root: Path, line: str, **values: int) -> ParsedStack:
    (root / "m").mkdir()
    (root / "m" / "main.tf").write_text(QUEUE)
    module = f'variable "n" {{}}\nmodule "m" {{\n  source = "./m"\n  {line}\n}}\n'
    (root / "main.tf").write_text(module)
    return parse_stack(root, ParseOptions(var_overrides=dict(values)))


@pytest.mark.parametrize(
    ("line", "attribute", "reason"),
    [
        ("count = var.n", "count", "variable has no value: n"),
        ("for_each = toset(var.n)", "for_each", "variable has no value: n"),
        ("count = -1", "count", "count must be a whole number of zero or more, got -1"),
        ("count = 100000", "count", "count of 100000 is over the limit of 10000"),
        ("count = 1e999", "count", "1e999: the number is too large or too small"),
    ],
)
def test_an_unknown_number_of_modules_is_told(
    tmp_path: Path, line: str, attribute: str, reason: str
) -> None:
    stack = parse(tmp_path, line)
    assert [r.address for r in stack.resources] == ["module.m[*].aws_sqs_queue.q"]
    (found,) = [u for u in stack.unknowns if u.address == "module.m[*]"]
    assert (found.attribute, found.reason, found.fillable) == (attribute, reason, False)


def test_a_known_number_is_not(tmp_path: Path) -> None:
    stack = parse(tmp_path, "count = var.n", n=2)
    assert len(stack.resources) == 2
    assert stack.unknowns == []


def test_an_argument_without_a_variable_is_told(tmp_path: Path) -> None:
    stack = parse(tmp_path, 'count = 2\n  size = 5\n  name = "x"')
    (warning,) = stack.warnings
    assert (warning.code, warning.what) == ("module_argument_unknown", "module m")
    assert "is given name, size, which it has no variable for" in warning.message
