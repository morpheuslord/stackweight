"""The one comment a build writes on a pull request, against stand-ins for GitHub and GitLab."""

import json
import re
import shlex
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml
from click.testing import Result
from support.code_host import CodeHost, serving
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.cli.build_cmd import rules_in
from stackweight.cli.gate import parse_gates
from stackweight.cli.pull_request import (
    LONGEST,
    CommentError,
    PullRequest,
    find_pull_request,
    fitted,
    marked,
    publish,
    with_limits,
)
from stackweight.cli.tag_rules import parse_tag_rules
from stackweight.policy.tags import parse_tag_rule

FIXTURES = Path(__file__).parent.parent / "fixtures"
TOKEN = "ghs_not-a-real-token"
MARK = marked("shop")


@pytest.fixture(params=["github", "gitlab"])
def host(request: pytest.FixtureRequest) -> Iterator[CodeHost]:
    with serving(request.param) as made:
        yield made


def at(host: CodeHost) -> PullRequest:
    repository = "acme/shop" if host.kind == "github" else "7"
    return PullRequest(host.kind, host.url, repository, 12, TOKEN)  # type: ignore[arg-type]


def put(host: CodeHost, text: str = "### Now") -> str:
    return publish(at(host), text, "shop", sleep=lambda _s: None)


# -- one comment -------------------------------------------------------------------------------


def test_the_second_build_changes_the_first_ones_comment(host: CodeHost) -> None:
    host.add("Looks good", "ana")
    assert put(host, "### First") == "written"
    assert put(host, "### Second") == "updated"
    assert [r["body"] for r in host.rows] == ["Looks good", f"{MARK}\n### Second"]
    (method, path, headers) = host.seen[-1]
    if host.kind == "github":
        assert (method, path) == ("PATCH", "/repos/acme/shop/issues/comments/101")
        assert headers["Authorization"] == f"Bearer {TOKEN}"
    else:
        assert (method, path) == ("PUT", "/projects/7/merge_requests/12/notes/101")
        assert headers["PRIVATE-TOKEN"] == TOKEN


def test_it_is_found_after_hundreds_of_others(host: CodeHost) -> None:
    for i in range(250):
        host.add(f"comment {i}", "ana")
    put(host)
    assert put(host) == "updated"
    assert len(host.rows) == 251


def test_a_copy_of_the_mark_by_somebody_else_is_left_alone(host: CodeHost) -> None:
    theirs = host.add(f"{MARK}\nI wrote this", "mallory")
    assert put(host) == "written"
    assert theirs["body"].endswith("I wrote this")


def test_two_projects_in_one_repository_have_a_comment_each(host: CodeHost) -> None:
    put(host)
    publish(at(host), "### Other", "warehouse")
    assert len(host.rows) == 2


def test_a_personal_token_only_finds_its_own(host: CodeHost) -> None:
    host.me = "ana"
    host.add(f"{MARK}\nold", "github-actions[bot]", "Bot")
    assert put(host) == "written"
    assert put(host) == "updated"


# -- when the host has a bad day ---------------------------------------------------------------


def test_a_busy_host_is_asked_again(host: CodeHost) -> None:
    host.say = [(503, {}), (429, {"Retry-After": "2"})]
    waited: list[float] = []
    assert publish(at(host), "### Now", "shop", sleep=waited.append) == "written"
    assert waited == [1.0, 4.0]


def test_a_lost_answer_leaves_no_second_comment(host: CodeHost) -> None:
    host.lose_answer = True
    assert put(host) == "updated"
    assert len(host.rows) == 1


@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_token_that_may_not_write(host: CodeHost, status: int) -> None:
    host.me = "ana"
    host.say = [(200, {}), (status, {})]
    with pytest.raises(CommentError, match="may not write here") as caught:
        put(host)
    assert TOKEN not in f"{caught.value}{caught.value.hint}{at(host)!r}"


def test_a_redirect_is_not_followed(host: CodeHost) -> None:
    host.say = [(200, {}), (302, {"Location": "https://elsewhere.example/"})]
    with pytest.raises(CommentError, match="answered 302"):
        put(host)
    assert len(host.seen) == 2


def test_a_host_that_is_away() -> None:
    gone = PullRequest("github", "http://127.0.0.1:9", "acme/shop", 12, TOKEN)
    with pytest.raises(CommentError, match="can't be reached"):
        publish(gone, "x", "shop", sleep=lambda _s: None)


def test_a_huge_text_is_cut_where_it_does_not_break(host: CodeHost) -> None:
    text = "### Head\n" + "| a row |\n" * 9000 + "\n<details>\n" + "- x\n" * 9000 + "</details>\n"
    put(host, text)
    body = host.rows[0]["body"]
    assert len(body) < 65_536
    assert body.count("<details>") == body.count("</details>") == 0
    assert body.endswith("| a row |\nThe rest is too long for a comment.\n")
    assert len(fitted("x" * 99_999)) <= LONGEST


# -- which pull request ------------------------------------------------------------------------


def github(
    tmp_path: Path, *, head: str | None = "acme/shop", name: str = "pull_request"
) -> dict[str, str]:
    event = {
        "pull_request": {
            "number": 12,
            "head": {"repo": {"full_name": head} if head else None},
            "base": {"repo": {"full_name": "acme/shop"}},
        }
    }
    (tmp_path / "event.json").write_text(json.dumps(event))
    return {
        "GITHUB_ACTIONS": "true",
        "GITHUB_EVENT_NAME": name,
        "GITHUB_EVENT_PATH": str(tmp_path / "event.json"),
        "GITHUB_REPOSITORY": "acme/shop",
        "GITHUB_TOKEN": TOKEN,
    }


GITLAB = {
    "GITLAB_CI": "true",
    "CI_API_V4_URL": "https://gitlab.example.com/api/v4",
    "CI_MERGE_REQUEST_IID": "12",
    "CI_MERGE_REQUEST_PROJECT_ID": "7",
    "CI_MERGE_REQUEST_SOURCE_PROJECT_ID": "7",
    "STACKWEIGHT_COMMENT_TOKEN": TOKEN,
}


def test_the_pull_request_is_found_from_the_build(tmp_path: Path) -> None:
    found = find_pull_request(github(tmp_path))
    assert found == PullRequest("github", "https://api.github.com", "acme/shop", 12, TOKEN)
    found = find_pull_request(GITLAB)
    assert found == PullRequest("gitlab", GITLAB["CI_API_V4_URL"], "7", 12, TOKEN)


@pytest.mark.parametrize("head", ["mallory/shop", None])
def test_a_fork_gets_no_comment_and_no_secrets(tmp_path: Path, head: str | None) -> None:
    assert "from a fork" in str(find_pull_request(github(tmp_path, head=head)))
    with pytest.raises(CommentError, match="a fork's code with your secrets"):
        find_pull_request(github(tmp_path, head=head, name="pull_request_target"))
    fork = GITLAB | {"CI_MERGE_REQUEST_SOURCE_PROJECT_ID": "8", "STACKWEIGHT_COMMENT_TOKEN": ""}
    assert "from a fork" in str(find_pull_request(fork))


def test_why_there_is_nothing_to_write_to(tmp_path: Path) -> None:
    assert "not a build" in str(find_pull_request({}))
    env = github(tmp_path)
    assert "GITHUB_TOKEN is not set" in str(find_pull_request(env | {"GITHUB_TOKEN": ""}))
    (tmp_path / "event.json").write_text("{}")
    assert "not for a pull request" in str(find_pull_request(env))
    assert "not for a merge" in str(find_pull_request(GITLAB | {"CI_MERGE_REQUEST_IID": ""}))
    no_token = find_pull_request(GITLAB | {"STACKWEIGHT_COMMENT_TOKEN": ""})
    assert "can read comments, not write them" in str(no_token)
    with pytest.raises(CommentError, match="not https"):
        find_pull_request(GITLAB | {"CI_API_V4_URL": "http://gitlab.example.com/api/v4"})


def test_limits_stand_under_the_heading() -> None:
    assert with_limits("### H\n\nrest", [], 0) == "### H\n\nrest"
    assert with_limits("### H\n\nrest", [], 2) == "### H\n\nWithin all 2 limits.\n\nrest"
    said = with_limits("### H\n\nrest", ["cost>+1%: $1 to $2, @all"], 2)
    assert said.startswith("### H\n\n**Over the limit:**\n\n- cost")
    assert "@all" not in said


# -- the command -------------------------------------------------------------------------------


def call(*args: object) -> Result:
    return CliRunner().invoke(app, [str(a) for a in args])


@pytest.fixture
def shop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The photo shop, recorded once, with a third server added since."""
    prices = []
    for cloud in ("aws", "azure"):
        rows = FIXTURES / "pricing" / "snapshots" / f"photo_shop_{cloud}.rows.jsonl"
        out = tmp_path / f"{cloud}.jsonl.gz"
        assert call("prices", "import", rows, "--out", out, "--source", "made up").exit_code == 0
        prices += ["--prices", str(out)]
    root = Path(shutil.copytree(FIXTURES / "systems" / "photo_shop", tmp_path / "shop"))
    monkeypatch.chdir(root)
    assert call("init").exit_code == 0
    (root / "load.yaml").rename(root / ".stackweight" / "load")
    assert call("push", "--commit", "-m", "Start", *prices).exit_code == 0
    main = root / "infra" / "main.tf"
    main.write_text(main.read_text().replace("count         = 2", "count         = 3"))
    return root


@pytest.mark.usefixtures("shop")
def test_a_build_comments_and_still_ends_on_its_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "summary.md"
    with serving("github") as host:
        env = github(tmp_path) | {"GITHUB_API_URL": host.url, "GITHUB_STEP_SUMMARY": str(summary)}
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        result = call("scan", "--ci", "--comment", "--fail-if", "cost>+1%")
        assert result.exit_code == 5, result.output
        assert json.loads(result.stdout)["limits_passed"]
        assert "comment written on #12" in result.stderr
        body = host.rows[0]["body"]
        assert body.startswith(f"{MARK}\n### Cost and load: $")
        assert "**Over the limit:**" in body
        assert "api-3 added" in body
        assert body.endswith("\nCompared with scan 1 on main.\n")
        assert summary.read_text() in body
        again = call("scan", "--comment", "--fail-if", "cost>+90%")
        assert again.exit_code == 0, again.output
        assert "comment updated on #12" in again.stderr
        assert "Within the limit." in host.rows[0]["body"]
        # A host that refuses is no reason to stop the build.
        host.say = [(403, {})] * 2
        refused = call("scan", "--comment")
        assert refused.exit_code == 0
        assert "note: no comment, because the token may not write here (403)" in refused.stderr
        assert "pull-requests: write" in refused.stderr
    assert TOKEN not in result.output + again.output + refused.output


@pytest.mark.usefixtures("shop")
def test_a_forks_build_with_secrets_stops_before_it_reads_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = github(tmp_path, head="mallory/shop", name="pull_request_target")
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    result = call("scan", "--comment")
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "Start it with pull_request instead" in result.stderr


# -- the guide ---------------------------------------------------------------------------------


def test_the_files_in_the_guide_are_whole_and_ask_for_no_more_than_they_need() -> None:
    root = Path(__file__).parents[4]
    guide = (root / "docs" / "getting-started" / "pull-requests.md").read_text(encoding="utf-8")
    blocks = re.findall(r"(?s)```yaml title=[^\n]*\n(.*?)```", guide)
    hub, lab = (yaml.safe_load(block) for block in blocks)
    assert hub["permissions"] == {"contents": "read", "pull-requests": "write"}
    assert set(hub[True]) == {"pull_request", "push"}  # YAML reads "on" as true
    step = hub["jobs"]["stackweight"]["steps"][-1]
    assert step["uses"] == "morpheuslord/stackweight@v<version>"
    action = yaml.safe_load((root / "action.yml").read_text(encoding="utf-8"))
    assert set(step["with"]) <= set(action["inputs"])
    assert re.findall(r"(?m)^\| `([a-z-]+)` \|", guide) == list(action["inputs"])
    template = "https://raw.githubusercontent.com/morpheuslord/stackweight/v<version>/ci/gitlab.yml"
    assert lab["include"] == [{"remote": template}]
    given = lab["variables"]
    limits, tags = given["STACKWEIGHT_FAIL_IF"], given["STACKWEIGHT_REQUIRE_TAGS"]
    assert rules_in(limits) == rules_in(step["with"]["fail-if"])
    assert rules_in(tags) == rules_in(step["with"]["require-tags"])
    assert len(parse_gates(rules_in(limits))) == len(parse_tag_rules(rules_in(tags))) == 2
    rules = guide.partition("```text\nowner ")[2].partition("```")[0]
    for line in ("owner " + rules).splitlines():
        parse_tag_rule(line.partition("   ")[0])


def test_every_command_in_the_guide_has_its_options() -> None:
    guide = Path(__file__).parents[4] / "docs" / "getting-started" / "pull-requests.md"
    text = guide.read_text(encoding="utf-8")
    lines = re.findall(r"(?m)^(?:\$ )?(stackweight .*)$", text)
    assert len(lines) > 1
    for line in lines:
        words = shlex.split(line)
        helped = re.sub(r"\x1b\[[0-9;]*m", "", call(words[1], "--help").output)
        for word in words:
            assert not word.startswith("--") or word in helped, line
