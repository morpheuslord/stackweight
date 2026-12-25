from typer.testing import CliRunner

import stackweight
from stackweight.cli.app import app


def test_version_flag() -> None:
    r = CliRunner().invoke(app, ["--version"])
    assert r.exit_code == 0
    assert r.stdout.strip() == f"stackweight {stackweight.__version__}"


def test_parse_help_exists() -> None:
    r = CliRunner().invoke(app, ["parse", "--help"])
    assert r.exit_code == 0
    assert "Parse a stack into a ParsedStack JSON file" in r.stdout
