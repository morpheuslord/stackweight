import subprocess
import sys

import pytest
from typer.testing import CliRunner

import stackweight
from stackweight.cli.app import COMMANDS, app, load_command


def test_version_flag() -> None:
    r = CliRunner().invoke(app, ["--version"])
    assert r.exit_code == 0
    assert r.stdout.strip() == f"stackweight {stackweight.__version__}"


def test_parse_help_exists() -> None:
    r = CliRunner().invoke(app, ["parse", "--help"])
    assert r.exit_code == 0
    assert "Parse a stack into a ParsedStack JSON file" in r.stdout


@pytest.mark.parametrize("name", COMMANDS)
def test_the_listed_line_is_the_commands_own(name: str) -> None:
    command = load_command(name)
    assert command.name == name
    first = " ".join((command.help or "").split("\n\n")[0].split())
    assert first == COMMANDS[name][1]


def test_help_lists_every_command_without_importing_them() -> None:
    code = (
        "import sys\n"
        "from typer.testing import CliRunner\n"
        "from stackweight.cli.app import app\n"
        "out = CliRunner().invoke(app, ['--help']).stdout\n"
        "print(out)\n"
        "print(sorted(m for m in sys.modules if m.startswith('stackweight.')))\n"
    )
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert all(name in run.stdout for name in COMMANDS)
    assert "stackweight.cli.app" in run.stdout
    assert "stackweight.catalog" not in run.stdout
    assert "stackweight.parsers" not in run.stdout


def test_an_unknown_command_is_a_usage_error() -> None:
    r = CliRunner().invoke(app, ["prase"])
    assert r.exit_code == 2
    assert "No such command" in r.output
