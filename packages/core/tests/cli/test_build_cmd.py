"""``stackweight ci``, the GitHub Action and the GitLab template, which only run it."""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml
from click.testing import Result
from support.code_host import serving
from typer.testing import CliRunner

from stackweight import __version__
from stackweight.cli import build_cmd
from stackweight.cli.app import app
from stackweight.cli.build_cmd import Job, job_of, rules_in

ROOT = Path(__file__).parents[4]
FIXTURES = Path(__file__).parent.parent / "fixtures"
PROJECT = "0198a3b4-0000-7000-8000-000000000001"
SERVER = "https://sw.example.com"


def call(*args: object) -> Result:
    return CliRunner().invoke(app, [str(a) for a in args])


@pytest.fixture(autouse=True)
def nowhere(monkeypatch: pytest.MonkeyPatch) -> None:
    """Leave out what the build that runs these tests says about itself."""
    for name in ("GITHUB_ACTIONS", "GITLAB_CI", "GITHUB_STEP_SUMMARY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def shop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = Path(shutil.copytree(FIXTURES / "systems" / "photo_shop", tmp_path / "shop"))
    monkeypatch.chdir(root)
    assert call("init").exit_code == 0
    return root


def event(folder: Path, data: dict[str, Any], **more: str) -> dict[str, str]:
    path = folder / "event.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_PATH": str(path)} | more


def asked(head: str = "acme/shop", login: str = "ana") -> dict[str, Any]:
    side = {"repo": {"full_name": "acme/shop"}}
    request = {"number": 12, "head": {"repo": {"full_name": head}}, "base": side}
    return {"pull_request": request | {"user": {"login": login}}}


def test_what_a_build_on_github_is_for(tmp_path: Path) -> None:
    assert job_of(event(tmp_path, asked())) == Job("request")
    assert job_of(event(tmp_path, asked("mallory/shop"))).stranger
    assert job_of(event(tmp_path, asked(login="dependabot[bot]"))).stranger
    pushed = {
        "repository": {"default_branch": "trunk"},
        "head_commit": {"message": "Add a server"},
    }
    main = event(tmp_path, pushed, GITHUB_REF="refs/heads/trunk")
    assert job_of(main) == Job("record", "Add a server")
    # A scan of another branch must never be recorded as the main one.
    assert job_of(main | {"GITHUB_REF": "refs/heads/try"}) == Job("check")
    assert job_of(main | {"GITHUB_REF": "refs/tags/trunk"}) == Job("check")


def test_what_a_build_on_gitlab_is_for() -> None:
    env = {"GITLAB_CI": "true", "CI_DEFAULT_BRANCH": "main", "CI_COMMIT_TITLE": "Add a server"}
    assert job_of(env | {"CI_COMMIT_BRANCH": "main"}) == Job("record", "Add a server")
    assert job_of(env | {"CI_COMMIT_BRANCH": "try"}) == Job("check")
    request = env | {"CI_MERGE_REQUEST_IID": "3", "CI_MERGE_REQUEST_PROJECT_ID": "7"}
    assert job_of(request) == Job("request")
    assert job_of(request | {"CI_MERGE_REQUEST_SOURCE_PROJECT_ID": "7"}) == Job("request")
    assert job_of(request | {"CI_MERGE_REQUEST_SOURCE_PROJECT_ID": "8"}).stranger
    assert job_of({}) == Job("check")


def test_rules_in_a_variable() -> None:
    assert rules_in(None) == rules_in(" \n;") == []
    assert rules_in("cost>+10%; users<1,000\n env=a|b for x, y\n") == [
        "cost>+10%",
        "users<1,000",
        "env=a|b for x, y",
    ]


@pytest.mark.usefixtures("shop")
def test_tags_need_no_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_REQUIRE_TAGS", "Name for aws_instance")
    assert call("ci").exit_code == 0
    with serving("github") as host:
        env = event(tmp_path, asked(), GITHUB_API_URL=host.url, GITHUB_REPOSITORY="acme/shop")
        for name, value in (env | {"GITHUB_TOKEN": "ghs_not-a-real-token"}).items():
            monkeypatch.setenv(name, value)
        result = call("ci", "--require-tag", "owner for aws_instance")
        assert result.exit_code == 5, result.output
        body = host.rows[0]["body"]
    assert "\n### Tags of the resources\n\n**Tags to fix:**\n" in body
    assert "infra/main.tf:6" in body
    assert "tags to fix: api-1 in base and 1 more like it (infra/main.tf:6): no" in result.stderr


@pytest.mark.usefixtures("shop")
def test_a_build_without_the_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_URL", SERVER)
    monkeypatch.setenv("STACKWEIGHT_FAIL_IF", "cost>+10%")
    result = call("ci")
    assert result.exit_code == 1
    assert "there is no key for the server" in result.stderr
    # A fork gets none, so its code is only held against the rules about tags.
    for name, value in event(tmp_path, asked("mallory/shop")).items():
        monkeypatch.setenv(name, value)
    fork = call("ci")
    assert fork.exit_code == 0, fork.output
    assert "gets no secrets" in fork.stderr
    assert fork.stdout == ""
    assert call("ci", "--require-tag", "owner").exit_code == 5


@pytest.mark.usefixtures("shop")
def test_a_folder_without_its_project(monkeypatch: pytest.MonkeyPatch) -> None:
    """A first scan keeps every limit on a change, so it must not be taken for one."""
    monkeypatch.setenv("STACKWEIGHT_AGENT_URL", SERVER)
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", "swk_not_real")
    result = call("ci", "--fail-if", "cost>+1%")
    assert result.exit_code == 1
    assert "Add .stackweight/project to git" in result.stderr


def test_what_it_runs(shop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = shop / ".stackweight" / "project"
    project.write_text(f'server = "{SERVER}"\nproject_id = "{PROJECT}"\n{project.read_text()}')
    ran: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(build_cmd, "scan_cmd", lambda **k: ran.append(("scan", k)))
    monkeypatch.setattr(build_cmd, "push_cmd", lambda **k: ran.append(("push", k)))
    pushed = {"repository": {"default_branch": "main"}, "head_commit": {"message": "Hello"}}
    env = {
        "STACKWEIGHT_AGENT_URL": SERVER,
        "STACKWEIGHT_AGENT_KEY": "swk_not_real",
        "STACKWEIGHT_FAIL_IF": "cost>+10%\nusers<100",
        "STACKWEIGHT_REQUIRE_TAGS": "owner",
    }
    for name, value in (env | event(tmp_path, asked())).items():
        monkeypatch.setenv(name, value)
    assert call("ci", "--fail-if", "cost>5k").exit_code == 0
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    event(tmp_path, pushed)
    assert call("ci", "-C", shop).exit_code == 0
    (scan, checked), (push, recorded) = ran
    assert (scan, checked["comment"], checked["require_tag"]) == ("scan", True, ["owner"])
    assert checked["fail_if"] == ["cost>5k", "cost>+10%", "users<100"]
    # What is merged is recorded, whatever the limits say about it.
    assert (push, recorded) == ("push", {"message": "Hello", "commit": True, "folder": shop})


# -- the files that run it ---------------------------------------------------------------------


def test_the_action_hands_on_its_inputs_and_puts_none_into_a_script() -> None:
    action = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
    steps = action["runs"]["steps"]
    assert len(action["description"]) <= 125  # the most that GitHub Marketplace takes
    for step in steps:
        assert "${{" not in step.get("run", "")
        assert "uses" not in step or len(step["uses"].partition("@")[2]) == 40
    given = " ".join(steps[-1]["env"].values())
    assert {n for n in action["inputs"] if f"inputs.{n}" in given} == set(action["inputs"])
    assert steps[-1]["run"] == '"$COMMAND" ci -C "$FOLDER"'


def test_the_template_installs_this_version() -> None:
    template = yaml.safe_load((ROOT / "ci" / "gitlab.yml").read_text(encoding="utf-8"))
    install, run = template["stackweight"]["script"]
    assert install.endswith(f'"stackweight=={__version__}"')
    assert run == "stackweight ci"
