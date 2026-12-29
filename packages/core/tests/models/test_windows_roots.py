"""Roots that 1.0.2 wrote with backslashes on Windows are the roots they are elsewhere."""

from __future__ import annotations

import json
from pathlib import Path

from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.repo.project import Repository

TEMPLATE = "Resources:\n  Logs: {Type: AWS::S3::Bucket}\n"


def test_a_stored_scan_gets_its_resources_back(tmp_path: Path) -> None:
    for name in ("one", "two"):
        (tmp_path / "aws" / name).mkdir(parents=True)
        (tmp_path / "aws" / name / "logs.yaml").write_text(TEMPLATE)
    stack = parse_stack(tmp_path, ParseOptions())
    assert {d.root for d in stack.deployments} == {"aws/one/logs.yaml", "aws/two/logs.yaml"}
    old = json.loads(stack.to_canonical_json())
    for deployment in old["deployments"]:
        deployment["root"] = deployment["root"].replace("/", "\\")
        deployment["providers"] = []
    for resource in old["resources"]:
        resource["deployment"] = None
    assert ParsedStack.model_validate_json(json.dumps(old)) == stack


def test_a_name_with_a_backslash_beside_slashes_stays(tmp_path: Path) -> None:
    folder = tmp_path / ".stackweight"
    folder.mkdir()
    (folder / "project").write_text(
        'name = "x"\n'
        '[[deployment]]\nname = "a"\nroot = "aws\\\\one\\\\logs.yaml"\n'
        '[[deployment]]\nname = "b"\nroot = "aws/o\\\\ne"\n'
    )
    entries = Repository(tmp_path).project().deployments
    assert [e.root for e in entries] == ["aws/one/logs.yaml", "aws/o\\ne"]
