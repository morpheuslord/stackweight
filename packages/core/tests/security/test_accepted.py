"""Problems that somebody leaves as they are: how long that holds, and the file they are in."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from support.running import SHOP
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.security.accepted import AcceptedError, accept, read_accepted, write_accepted
from stackweight.security.model import Accepted, SecurityMap, SecurityProblem
from stackweight.security.problems import without_accepted

TODAY = date(2026, 12, 29)
PROBLEM = SecurityProblem(
    key="firewall:web",
    title="web is open on port 22.",
    action="soon",
    resources=["aws_instance.web"],
)
SAID = Accepted(key=PROBLEM.key, title=PROBLEM.title, action="soon", reason="The office uses it")


def left(problem: SecurityProblem, said: Accepted) -> bool:
    found, held = without_accepted([problem], [said], TODAY)
    assert len(found) + len(held) == 1
    return bool(held)


def test_it_holds_for_the_problem_as_it_was() -> None:
    assert left(PROBLEM, SAID)
    assert left(PROBLEM.model_copy(update={"action": "look"}), SAID)  # less pressing now
    assert not left(PROBLEM.model_copy(update={"action": "now"}), SAID)
    assert not left(PROBLEM.model_copy(update={"title": "web is open on port 3389."}), SAID)
    assert not left(PROBLEM.model_copy(update={"key": "firewall:db"}), SAID)


def test_it_ends_after_its_last_day() -> None:
    assert left(PROBLEM, SAID.model_copy(update={"until": TODAY}))
    assert not left(PROBLEM, SAID.model_copy(update={"until": TODAY - timedelta(days=1)}))


def run(*args: str, code: int = 0) -> str:
    result = CliRunner().invoke(
        app, ["security", str(SHOP), "--cloud", str(SHOP / "changed"), *args]
    )
    assert result.exit_code == code, result.output
    return result.output


def test_the_terminal_writes_the_list_and_goes_by_it(tmp_path: Path) -> None:
    file = tmp_path / "accepted.yaml"
    listed = ("--accepted", str(file))
    assert "3 to look at" in run(*listed)
    until = (datetime.now(UTC).date() + timedelta(days=30)).isoformat()
    queue = "aws_sqs_queue.orders"
    text = run(*listed, "--accept", queue, "--reason", "Made next week", "--until", until)
    assert "2 to look at" in text
    assert f"Made next week, until {until}" in text
    assert text == run(*listed)  # the file says it from now on
    [held] = read_accepted(file)
    assert (held.key, held.action) == (f"missing:{queue}", "look")
    run(*listed, "--accept", queue, "--reason", "Not needed any more")  # says it anew
    assert [a.reason for a in read_accepted(file)] == ["Not needed any more"]


@pytest.mark.parametrize(
    ("args", "code", "said"),
    [
        (["--accept", "aws_vpc.nothing", "--reason", "Because"], 1, "there is no problem with"),
        (["--accept", "aws_instance.api[0]", "--reason", "Because"], 1, "Name one of these"),
        (["--accept", "aws_sqs_queue.orders", "--reason", " a "], 1, "has to say something"),
        (["--accept", "aws_sqs_queue.orders"], 2, "--accept needs --reason"),
        (["--reason", "Because"], 2, "--accept needs --reason"),
        (["--until", "2027-01-01"], 2, "--until belongs to them"),
        (
            ["--accept", "aws_sqs_queue.orders", "--reason", "Because", "--until", "2020-01-01"],
            1,
            "is over already",
        ),
    ],
)
def test_what_cannot_be_accepted_changes_nothing(
    tmp_path: Path, args: list[str], code: int, said: str
) -> None:
    file = tmp_path / "accepted.yaml"
    assert said in run("--accepted", str(file), *args, code=code)
    assert not file.exists()


def test_the_file_keeps_its_words(tmp_path: Path) -> None:
    file = tmp_path / "accepted.yaml"
    assert read_accepted(file) == []
    one = SAID.model_copy(update={"until": TODAY, "reason": "Übergang: #1 'so'"})
    write_accepted(file, [SAID.model_copy(update={"key": "z"}), one])
    assert read_accepted(file) == [one, SAID.model_copy(update={"key": "z"})]
    quoted = file.read_text(encoding="utf-8").replace("until: 2026-12-29", 'until: "2026-12-29"')
    file.write_text(quoted, encoding="utf-8")
    assert read_accepted(file)[0].until == TODAY


@pytest.mark.parametrize("text", ["[", "a: 1", "- key: x", "- 1"])
def test_a_file_that_is_no_list_is_refused(tmp_path: Path, text: str) -> None:
    file = tmp_path / "accepted.yaml"
    file.write_text(text, encoding="utf-8")
    with pytest.raises(AcceptedError, match=r"accepted\.yaml"):
        read_accepted(file)


def test_what_is_accepted_already_can_be_said_anew() -> None:
    found = SecurityMap.model_validate(
        {
            "read_at": datetime.now(UTC),
            "tool": "cloudg",
            "accepted": [{"problem": PROBLEM, "reason": "Before"}],
        }
    )
    [new] = accept(found, "aws_instance.web", "After", None, [SAID])
    assert new.reason == "After"
