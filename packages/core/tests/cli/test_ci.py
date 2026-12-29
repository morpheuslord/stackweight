"""``scan`` and ``push`` in a build: no question, JSON, limits and the comment."""

import json
import shutil
from pathlib import Path

import pytest
from click.testing import Result
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.cli.tag_rules import with_tags
from stackweight.policy.tags import Untagged, parse_tag_rule

FIXTURES = Path(__file__).parent.parent / "fixtures"


def call(*args: object) -> Result:
    return CliRunner().invoke(app, [str(a) for a in args])


@pytest.fixture(scope="module")
def prices(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    folder, flags = tmp_path_factory.mktemp("prices"), []
    for cloud in ("aws", "azure"):
        rows = FIXTURES / "pricing" / "snapshots" / f"photo_shop_{cloud}.rows.jsonl"
        out = folder / f"{cloud}.jsonl.gz"
        made = call("prices", "import", rows, "--out", out, "--source", "made up")
        assert made.exit_code == 0, made.output
        flags += ["--prices", str(out)]
    return flags


@pytest.fixture
def shop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prices: list[str]) -> Path:
    """The photo shop, recorded once, with a third server added since."""
    root = Path(shutil.copytree(FIXTURES / "systems" / "photo_shop", tmp_path / "shop"))
    monkeypatch.chdir(root)
    assert call("init").exit_code == 0
    (root / "load.yaml").rename(root / ".stackweight" / "load")
    first = call("push", "--commit", "-m", "Start", *prices)
    assert first.exit_code == 0, first.output
    main = root / "infra" / "main.tf"
    main.write_text(
        main.read_text().replace("count         = 2", "count         = 3"), encoding="utf-8"
    )
    return root


def test_a_build_gets_json_and_a_comment(shop: Path) -> None:
    result = call("scan", "--ci", "--markdown", "out/change.md", "--fail-if", "cost>+50%")
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert (data["changed"], data["priced"], data["limits_passed"]) == (True, True, [])
    assert float(data["after"]["total_usd"]) > float(data["before"]["total_usd"])
    text = (shop / "out" / "change.md").read_text()
    assert text.startswith("### Cost and load: $")
    assert "api-3 added" in text


@pytest.mark.usefixtures("shop")
def test_a_limit_ends_the_build(shop: Path) -> None:
    result = call("scan", "--ci", "--fail-if", "cost>+1%", "--fail-if", "users<1000")
    assert result.exit_code == 5
    (line,) = json.loads(result.stdout)["limits_passed"]
    assert line.startswith("cost>+1%: $")
    assert f"limit passed: {line}" in result.stderr
    # The same words for a person, without --ci.
    said = call("scan", "--fail-if", "cost>+1%")
    assert said.exit_code == 5
    assert "Nothing is saved yet." in said.stdout
    assert shop.exists()


@pytest.mark.usefixtures("shop")
def test_a_push_over_its_limit_records_nothing() -> None:
    stopped = call("push", "--ci", "--fail-if", "cost>+1%", "-m", "Third server")
    assert stopped.exit_code == 5
    assert json.loads(stopped.stdout)["saved"] is None
    assert "Third server" not in call("log").stdout
    told = call("push", "--fail-if", "cost>+1%")
    assert "Nothing was saved, because a limit was passed." in told.stdout
    fine = call("push", "--ci", "--fail-if", "cost>+50%", "-m", "Third server")
    assert fine.exit_code == 0, fine.output
    assert json.loads(fine.stdout)["saved"]["message"] == "Third server"
    assert "Third server" in call("log").stdout


@pytest.mark.usefixtures("shop")
def test_a_limit_on_the_total_holds_when_nothing_changed() -> None:
    assert call("push", "--ci", "-m", "Third server").exit_code == 0
    assert call("push", "--ci", "--fail-if", "cost>10").exit_code == 5
    assert call("push", "--ci", "--fail-if", "cost>+10").exit_code == 0


def test_a_first_scan_has_a_comment_too(shop: Path, prices: list[str]) -> None:
    shutil.rmtree(shop / ".stackweight" / "history")
    result = call("scan", "--ci", "--markdown", "change.md", "--fail-if", "cost>+1%", *prices)
    assert result.exit_code == 0, result.output
    text = (shop / "change.md").read_text()
    assert text.startswith("### Cost and load: the first scan of shop\n\nIt costs $")
    assert " a month. It holds " in text


def test_without_prices_a_limit_on_the_cost_fails(shop: Path) -> None:
    project = shop / ".stackweight" / "project"
    lines = [line for line in project.read_text().splitlines() if not line.startswith("prices")]
    project.write_text("\n".join(lines) + "\n")
    result = call("scan", "--ci", "--markdown", "change.md", "--fail-if", "cost>+10%")
    assert result.exit_code == 5
    assert "cost>+10%: the cost is not known" in result.stderr
    assert "There is no price" in (shop / "change.md").read_text()


def test_a_deployment_that_cannot_be_read(shop: Path) -> None:
    (shop / "photos" / "main.tf").write_text('resource "aws_s3_bucket" {\n')
    result = call("scan", "--ci", "--markdown", "change.md", "--fail-if", "cost>+10%")
    assert result.exit_code == 1
    assert json.loads(result.stdout)["not_read"][0]["file"] == "photos/main.tf"
    assert "photos/main.tf" in (shop / "change.md").read_text()


@pytest.mark.usefixtures("shop")
@pytest.mark.parametrize("command", ["scan", "push"])
def test_a_limit_that_is_none_is_a_usage_error(command: str) -> None:
    result = call(command, "--ci", "--fail-if", "cost up")
    assert result.exit_code == 2
    assert "is not a limit" in result.stderr


def test_a_checkout_without_history_is_not_taken_for_a_first_scan(shop: Path) -> None:
    shutil.rmtree(shop / ".stackweight" / "history")
    project = shop / ".stackweight" / "project"
    project.write_text(
        'server = "https://sw.example.com"\nproject_id = "0198a3b4-0000-7000-8000-000000000001"\n'
        + project.read_text()
    )
    result = call("scan", "--ci", "--offline", "--fail-if", "cost>+1%")
    assert result.exit_code == 1
    assert "there is no scan here to compare with" in result.stderr


def test_a_missing_tag_ends_the_build(shop: Path) -> None:
    rules = ("--require-tag", "Name for aws_instance", "--require-tag", "env=prod for aws_sqs_*")
    result = call("scan", "--ci", *rules, "--fail-if", "cost>1")
    assert result.exit_code == 5
    answer = json.loads(result.stdout)
    assert len(answer["limits_passed"]) == 1
    queue = answer["tags_to_fix"][0]
    assert (queue["type"], queue["file"], queue["line"]) == ("aws_sqs_queue", "infra/main.tf", 32)
    assert queue["problems"] == ["no env tag"]
    assert "tags to fix: events queue in base (infra/main.tf:32): no env tag" in result.stderr
    assert "limit passed: cost>1: " in result.stderr
    told = call("push", "--require-tag", "owner", "-m", "Third server")
    assert told.exit_code == 5
    assert "Nothing was saved, because tags are missing or wrong." in told.stdout
    fine = call("push", "--ci", *rules[:2], "-m", "Third server")
    assert fine.exit_code == 0, fine.output
    assert json.loads(call("scan", "--ci", *rules[:2]).stdout)["tags_to_fix"] == []
    typo = call("scan", "--ci", "--require-tag", "owner for aws_sqs")
    assert typo.exit_code == 0
    assert "note: no type of resource that can have tags is called aws_sqs" in typo.stderr
    assert call("scan", "--require-tag", "env=").exit_code == 2
    assert shop.exists()


def test_the_comment_says_which_tags_are_missing() -> None:
    rules = [parse_tag_rule("owner")]
    text = "### Cost and load: nothing changed\n\nrest\n"
    assert with_tags(text, [], []) == text
    assert "\n\nEvery resource has the tags it needs.\n\nrest" in with_tags(text, rules, [])
    many = [Untagged(f"q-{n}", f"aws_sqs_queue.q{n}", "t", ("no @owner tag",)) for n in range(23)]
    said = with_tags(text, rules, many)
    assert said.count("\n- ") == 21
    assert "- and 3 more, in the log of the build\n\nrest" in said
    assert "@owner" not in said
