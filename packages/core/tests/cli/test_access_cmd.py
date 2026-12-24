"""``stackweight access`` on the stack only Cloudflare may enter."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from stackweight.cli.app import app

STACKS = Path(__file__).parents[1] / "fixtures" / "stacks" / "terraform"


def test_the_table_says_who_gets_in_in_plain_words() -> None:
    result = CliRunner().invoke(app, ["access", str(STACKS / "edge_only")])
    assert result.exit_code == 0, result.output
    edge = next(line for line in result.output.splitlines() if line.startswith("aws_lb.edge"))
    assert "Cloudflare only" in edge
    assert "Cloudflare's addresses on 443" in edge
    assert "warning: SSH on aws_instance.bastion is open to the whole internet." in result.output


def test_json_and_a_failing_exit_code_for_ci(tmp_path: Path) -> None:
    out = tmp_path / "access.json"
    args = ["access", str(STACKS / "edge_only"), "--format", "json", "--out", str(out)]
    result = CliRunner().invoke(app, [*args, "--fail-on-findings"])
    assert result.exit_code == 1
    found = json.loads(out.read_text(encoding="utf-8"))
    assert {f["code"] for f in found["findings"]} >= {"admin_port_open"}


def test_a_stack_with_no_network_has_no_findings(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(
        'resource "aws_sqs_queue" "q" { name = "q" }\n', encoding="utf-8"
    )
    result = CliRunner().invoke(app, ["access", str(tmp_path), "--fail-on-findings"])
    assert result.exit_code == 0, result.output
    assert "nothing in this stack listens on a network" in result.output
    assert "Findings: none" in result.output


def test_a_path_without_a_stack_is_an_error(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["access", str(tmp_path)])
    assert result.exit_code == 1
    assert "error:" in result.output
