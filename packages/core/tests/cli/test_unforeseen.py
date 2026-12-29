"""An error that no command foresaw ends in one line that names what was read."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.parsers.terraform.parser import TerraformParser


@pytest.fixture
def broken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A stack whose parser fails in a way that nobody thought of."""

    def fail(*_: object) -> None:
        raise AttributeError("'list' object has no\n  attribute 'items'")

    monkeypatch.setattr(TerraformParser, "parse_root_with_files", fail)
    (tmp_path / "live").mkdir()
    (tmp_path / "live" / "main.tf").write_text('variable "a" {}\n')
    (tmp_path / "prod.tfvars").write_text("a = 1\n")
    values = str(tmp_path / "prod.tfvars")
    return ["parse", str(tmp_path), "-f", values, "--out", str(tmp_path / "out.json")]


def test_one_line_names_the_files(broken: list[str]) -> None:
    result = CliRunner().invoke(app, broken)
    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert result.stderr.count("\n") == 1
    assert result.stderr.startswith(
        "error: stopped while reading the Terraform in live, with the values in prod.tfvars "
        "(AttributeError: 'list' object has no attribute 'items'). "
    )
    assert "stackweight --traceback" in result.stderr


@pytest.mark.parametrize(
    ("flags", "env"), [(["--traceback"], {}), ([], {"STACKWEIGHT_TRACEBACK": "1"})]
)
def test_the_traceback_is_there_when_asked_for(
    broken: list[str], flags: list[str], env: dict[str, str]
) -> None:
    result = CliRunner().invoke(app, [*flags, *broken], env=env)
    assert isinstance(result.exception, AttributeError)


def test_parse_names_a_file_with_values_that_is_not_used(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text('variable "a" {}\n')
    (tmp_path / "prod.json").write_text("[1]")
    given = ["parse", str(tmp_path), "-f", str(tmp_path / "prod.json")]
    result = CliRunner().invoke(app, [*given, "--out", str(tmp_path / "out.json")])
    assert result.exit_code == 0
    assert "values in variable file prod.json is used: expected an object" in result.stderr


def test_scan_names_a_file_with_values_that_is_not_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "main.tf").write_text('variable "a" {}\nresource "aws_sqs_queue" "q" {}\n')
    (tmp_path / "bad.tfvars.json").write_text("{")
    (tmp_path / "good.tfvars").write_text('a = "x"\n')
    monkeypatch.chdir(tmp_path)
    assert CliRunner().invoke(app, ["init", "--name", "Shop"]).exit_code == 0
    good = CliRunner().invoke(app, ["scan", "--offline", "-f", "good.tfvars"])
    assert "warning" not in good.stderr
    result = CliRunner().invoke(app, ["scan", "--offline", "-f", "bad.tfvars.json", "--json"])
    assert result.exit_code == 0
    assert result.stderr.count("values in variable file bad.tfvars.json is used") == 1
