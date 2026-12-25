"""``stackweight load`` and the profile options of ``stackweight evaluate``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import Result
from support.fixture_snapshot import realistic_snapshot
from typer.testing import CliRunner

from stackweight.cli.app import app

FIXTURES = Path(__file__).parent.parent / "fixtures"
STACK = FIXTURES / "stacks" / "terraform" / "aws_autoscaled"
DEFINITIONS = FIXTURES / "definitions" / "aws_autoscaled.yaml"


def run(command: str, *args: str) -> Result:
    return CliRunner().invoke(
        app, [command, str(STACK), "--definitions", str(DEFINITIONS), "--quiet", *args]
    )


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory: pytest.TempPathFactory) -> str:
    return str(realistic_snapshot(tmp_path_factory.mktemp("prices")))


def test_the_table_answers_the_questions(snapshot: str) -> None:
    result = run("load", "--prices", snapshot, "--profile", "spike:to=5,rise=2m,hold=40m")
    assert result.exit_code == 0, result.output
    for text in (
        "Response time in ms",
        "HOLDS UNTIL",
        "Breaks first: aws_autoscaling_group.api: CPU is over capacity",
        "aws_autoscaling_group.api INSTANCES",
        "try: aws_autoscaling_group.api: keep at least",
        "What holds together",
        "Cost of this time:",
        "Assumed (change them in the definitions):",
        "Not known, so not part of the simulation:",
    ):
        assert text in result.stdout, text


def test_prices_are_optional_and_the_profile_of_the_file_is_used() -> None:
    result = run("load", "--assumptions")
    assert result.exit_code == 0, result.output
    assert "Profile: day" in result.stdout
    assert "documented: https://docs.aws.amazon.com/" in result.stdout


def test_check_fails_when_something_breaks(snapshot: str) -> None:
    broken = run("load", "--prices", snapshot, "--profile", "spike:to=9", "--check")
    assert broken.exit_code == 3
    held = run("load", "--prices", snapshot, "--profile", "steady", "--check")
    assert held.exit_code == 0


def test_json_holds_latency_limits_and_timeline(snapshot: str, tmp_path: Path) -> None:
    out = tmp_path / "load.json"
    result = run("load", "--prices", snapshot, "--format", "json", "--out", str(out))
    assert result.exit_code == 0, result.output
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data.keys() == {"latency", "limits", "timeline"}
    assert data["timeline"]["profile"]["kind"] == "day"


def test_a_csv_of_requests_per_minute(tmp_path: Path) -> None:
    file = tmp_path / "traffic.csv"
    file.write_text("time,requests\n" + "".join(f"{i},{3000 + 50 * i}\n" for i in range(60)))
    result = run("load", "--csv", str(file))
    assert result.exit_code == 0, result.output
    assert "Profile: points, 59 min" in result.stdout


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--profile", "wave"], "kind"),
        (["--profile", "spike"], "needs 'to'"),
        (["--profile", "day", "--csv", str(DEFINITIONS)], "not both"),
        (["--csv", str(DEFINITIONS)], "line"),
    ],
)
def test_a_wrong_profile_is_one_plain_line(args: list[str], message: str) -> None:
    result = run("load", *args)
    assert result.exit_code == 1
    assert message in result.output
    assert "Traceback" not in result.output


def test_evaluate_shows_the_profile_too(snapshot: str) -> None:
    result = run("evaluate", "--prices", snapshot, "--profile", "spike:to=5")
    assert result.exit_code == 0, result.output
    assert "Bottlenecks" in result.stdout
    assert "Breaks first: aws_autoscaling_group.api" in result.stdout
