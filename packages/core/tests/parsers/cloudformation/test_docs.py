"""The examples in the CloudFormation and CDK guides must give what the guides show."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from support.fixture_snapshot import realistic_snapshot
from support.templates import by_address, parse, value
from typer.testing import CliRunner

from stackweight.cli.app import app

ROOT = Path(__file__).parents[5]
GUIDES = ROOT / "docs" / "getting-started"


def blocks(guide: str, language: str) -> list[str]:
    """Return the guide's code blocks written in ``language``."""
    text = (GUIDES / guide).read_text(encoding="utf-8")
    return re.findall(rf"^```{language}\n(.*?)^```$", text, re.DOTALL | re.MULTILINE)


def test_the_template_leaves_unknown_what_the_guide_says(tmp_path: Path) -> None:
    stack = parse(tmp_path, {"web.yaml": blocks("cloudformation.md", "yaml")[0]}, variables={})
    shown = blocks("cloudformation.md", "console")[0]
    counts = f"{len(stack.resources)} resources, {len(stack.unknowns)} unknowns, 0 warnings"
    assert counts in shown
    assert not stack.warnings
    reasons = {u.reason for u in stack.unknowns}
    assert reasons == set(blocks("cloudformation.md", "text")[0].splitlines())


def test_the_parameter_file_turns_on_production(tmp_path: Path) -> None:
    files = {
        "web.yaml": blocks("cloudformation.md", "yaml")[0],
        "web.parameters.json": blocks("cloudformation.md", "json")[0],
    }
    stack = parse(tmp_path, files, variables={"AWS::Region": "eu-west-1"})
    assert not stack.unknowns
    found = by_address(stack)
    database = found["aws_db_instance.Database"]
    assert value(database, "instance_class") == "db.m6g.large"
    assert value(database, "multi_az") is True
    assert value(found["aws_instance.ServerA"], "instance_type") == "m6i.large"


def test_every_shape_of_parameter_file_in_the_guide_is_read(tmp_path: Path) -> None:
    template, *shapes = blocks("cloudformation.md", "yaml")
    assert len(shapes) == 4
    for number, shape in enumerate(shapes):
        files = {"web.yaml": template, "web.parameters.yaml": shape}
        given = {"AWS::Region": "eu-west-1"}
        found = by_address(parse(tmp_path / str(number), files, variables=given))
        assert value(found["aws_instance.ServerA"], "instance_type") == "m6i.large", shape


def test_the_cdk_app_costs_what_the_guide_shows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(ROOT)
    command, output = blocks("cdk.md", "console")[1].split("--prices prices.jsonl.gz\n")
    path = command.split()[-1]
    result = CliRunner().invoke(
        app, ["estimate", path, "--prices", str(realistic_snapshot(tmp_path))]
    )
    assert result.exit_code == 0, result.output
    printed = [line.rstrip() for line in result.stdout.splitlines()]
    for line in output.splitlines():
        if line == "..." or line.startswith("Prices:"):  # rows left out; named by its time
            continue
        cut = line.removesuffix(" ...")
        assert any(p == line or (cut != line and p.startswith(cut)) for p in printed), line
