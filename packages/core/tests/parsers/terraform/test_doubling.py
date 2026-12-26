"""Code that doubles with every line ends at a limit, long before the machine does."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from stackweight.models.left_out import left_out
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

QUEUE = 'resource "aws_sqs_queue" "q" {{\n  name = {0}\n}}\n'


def parse(root: Path, text: str) -> ParsedStack:
    (root / "main.tf").write_text(text)
    started = time.process_time()
    stack = parse_stack(root, ParseOptions())
    assert time.process_time() - started < 20
    return stack


def doubling(first: str, step: str, last: str) -> str:
    lines = "".join(f"  l{i} = {step.replace('L', f'local.l{i - 1}')}\n" for i in range(1, 60))
    return f"locals {{\n  l0 = {first}\n{lines}}}\n" + QUEUE.format(last)


@pytest.mark.parametrize(
    ("first", "step", "last", "reason"),
    [
        ('"text"', '"${L}${L}"', "local.l59", "a text would be longer than"),
        ('"text"', 'join("-", [L, L])', "local.l59", "a text would be longer than"),
        ('"text"', 'format("%s%s", L, L)', "local.l59", "a text would be longer than"),
        ('"text"', 'replace(L, "t", L)', "local.l59", "a text would be longer than"),
        (
            '"a\\nb"',
            'replace(indent(4000, L), "\\n", "\\n\\n")',
            "local.l59",
            "a text would be longer than",
        ),
        ("[1, 2]", "concat(L, L)", "length(local.l59)", "values in lists and maps"),
        ("[1, 2]", "[L, L]", "jsonencode(local.l59)", "values in lists and maps"),
        ("{ a = 1 }", "{ a = L, b = L }", "jsonencode(local.l59)", "values in lists and maps"),
    ],
)
def test_values_that_double(tmp_path: Path, first: str, step: str, last: str, reason: str) -> None:
    stack = parse(tmp_path, doubling(first, step, last))
    name = stack.resource("aws_sqs_queue.q").attributes["name"]
    assert reason in str(name.reason)


def test_modules_that_double(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("stackweight.parsers.terraform.module_eval.MAX_BLOCKS", 200)
    for level in range(40):
        folder = tmp_path / f"m{level}"
        folder.mkdir()
        calls = "".join(f'module "{n}" {{\n  source = "../m{level + 1}"\n}}\n' for n in "ab")
        (folder / "main.tf").write_text(QUEUE.format('"q"') + (calls if level < 39 else ""))
    stack = parse(tmp_path, 'module "m" {\n  source = "./m0"\n}\n')
    assert 0 < len(stack.resources) < 200
    (missing,) = left_out(stack.warnings)
    assert "more than 200 modules and resources; the rest is left out" in missing.reason


def test_a_file_over_the_limit_is_named_and_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("stackweight.parsers.terraform.loader.MAX_TEMPLATE_BYTES", 200)
    (tmp_path / "large.tf").write_text("# text\n" * 100)
    stack = parse(tmp_path, QUEUE.format('"q"'))
    (missing,) = left_out(stack.warnings)
    assert missing.file == "large.tf"
    assert len(stack.resources) == 1


@pytest.mark.parametrize(
    "number",
    [
        "1" + "0" * 1000,
        "pow(10, 300) * pow(10, 400)",
        'parseint(replace(format("%1000d", 1), " ", "9"), 10) * 2',
    ],
)
def test_numbers_too_long_to_write(tmp_path: Path, number: str) -> None:
    text = QUEUE.format('"q"').replace("name", f"count = {number}\n  name")
    stack = parse(tmp_path, text)
    assert [r.address for r in stack.resources] == ["aws_sqs_queue.q[*]"]
    assert "count" in {u.attribute for u in stack.unknowns}
