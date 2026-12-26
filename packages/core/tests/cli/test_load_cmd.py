"""``stackweight load`` and the profile options of ``stackweight evaluate``."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml
from click.testing import Result
from support.divided import definition, weighted_text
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


def test_check_fails_when_a_goal_is_missed(tmp_path: Path) -> None:
    """Nothing breaks on a steady day, but the answers take longer than was promised."""
    text = DEFINITIONS.read_text(encoding="utf-8")
    slow = tmp_path / "slow.yaml"
    slow.write_text(re.sub(r"(?m)^goals:.*\n(?:[ ].*\n)*", "", text) + "\ngoals: {p95: 5ms}\n")
    given = [app, ["load", str(STACK), "--definitions", str(slow), "--quiet", "--check"]]
    for more in (["--profile", "steady"], []):
        missed = CliRunner().invoke(given[0], [*given[1], *more])
        assert missed.exit_code == 3, missed.output
        assert "check: " in missed.stderr


def test_check_without_a_profile_looks_at_the_peak(tmp_path: Path) -> None:
    data = yaml.safe_load(DEFINITIONS.read_text(encoding="utf-8"))
    data.pop("load_profile", None)
    data["goals"] = {"p95": "1h"}
    file = tmp_path / "load.yaml"
    base = ["load", str(STACK), "--definitions", str(file), "--quiet", "--check"]
    file.write_text(yaml.safe_dump(data, sort_keys=False))
    held = CliRunner().invoke(app, base)
    assert held.exit_code == 0, held.output
    data["drivers"]["peak_factor"] = {"kind": "count", "value": 500}
    file.write_text(yaml.safe_dump(data, sort_keys=False))
    broken = CliRunner().invoke(app, base)
    assert broken.exit_code == 3, broken.output
    assert "no response time at the peak" in broken.stderr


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


def test_the_groups_of_a_balancer_are_listed(tmp_path: Path) -> None:
    stack, load = tmp_path / "stack", tmp_path / "load.yaml"
    stack.mkdir()
    (stack / "main.tf").write_text(weighted_text(), encoding="utf-8")
    load.write_text(yaml.safe_dump(definition(50, 8)), encoding="utf-8")
    done = CliRunner().invoke(app, ["load", str(stack), "--definitions", str(load)])
    assert done.exit_code == 0, done.output
    lines = [line.split() for line in done.output.splitlines()]
    rows = [r for r in lines if r[:2] == ["shop", "average"] and "aws_lb_listener.https," in r]
    assert [(r[2], r[3]) for r in rows] == [
        ("aws_instance.blue[0]", "90.0%"),
        ("aws_instance.green[0]", "10.0%"),
    ]
