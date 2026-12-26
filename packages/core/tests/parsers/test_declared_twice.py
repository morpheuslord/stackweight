"""Names given twice and things in the wrong place, which the tools refuse, are named."""

from __future__ import annotations

import json
from pathlib import Path

from stackweight.models.left_out import LeftOut, left_out
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack


def missing(root: Path, name: str, text: str) -> list[LeftOut]:
    (root / name).write_text(text)
    return left_out(parse_stack(root, ParseOptions()).warnings)


def test_a_terraform_resource_declared_twice(tmp_path: Path) -> None:
    queue = 'resource "aws_sqs_queue" "q" {\n  name = "q"\n}\n'
    (tmp_path / "a.tf").write_text(queue)
    (found,) = missing(tmp_path, "b.tf", "\n" + queue)
    assert (found.what, found.file, found.line) == ("resource aws_sqs_queue.q", "b.tf", 2)
    assert "a.tf:1" in found.reason


def test_an_override_is_not_a_second_declaration(tmp_path: Path) -> None:
    queue = 'resource "aws_sqs_queue" "q" {\n  name = "q"\n}\n'
    (tmp_path / "a.tf").write_text(queue)
    assert missing(tmp_path, "a_override.tf", queue) == []


def test_a_cloudformation_resource_declared_twice(tmp_path: Path) -> None:
    yaml = (
        "Resources:\n  Q:\n    Type: AWS::SQS::Queue\n  T:\n    Type: AWS::SNS::Topic\n"
        "  Q:\n    Type: AWS::SQS::Queue\n"
    )
    (found,) = missing(tmp_path, "a.yaml", yaml)
    assert (found.what, found.line) == ("Q", 6)
    (tmp_path / "a.yaml").unlink()
    queue = json.dumps({"Type": "AWS::SQS::Queue"})
    (found,) = missing(tmp_path, "a.json", f'{{"Resources": {{\n"Q": {queue},\n"Q": {queue}}}}}')
    assert (found.what, found.line) == ("Q", 3)


def test_a_cloudformation_resource_that_is_indented_too_far(tmp_path: Path) -> None:
    text = (
        "Resources:\n  Q:\n    Type: AWS::SQS::Queue\n    Disk:\n"
        "      Type: AWS::EC2::Volume\n      Properties: {Size: 500}\n"
    )
    (found,) = missing(tmp_path, "a.yaml", text)
    assert (found.what, found.line) == ("Disk in Q", 2)


def test_a_cloudformation_resource_without_a_type(tmp_path: Path) -> None:
    text = "Resources:\n  Q:\n    Type: AWS::SQS::Queue\n  D:\n    Tipe: AWS::EC2::Volume\n"
    (found,) = missing(tmp_path, "a.yaml", text)
    assert (found.what, found.line) == ("D", 4)
