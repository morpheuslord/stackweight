"""Signing in from a terminal and changing a project from there, against a real server."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import keyring
import pytest
from click.testing import Result
from keyring.backend import KeyringBackend
from server_support.actors import client_for
from server_support.history import LOAD, Repo, code, run_jobs, server
from server_support.scans import agent_token
from server_support.serving import serving
from typer.testing import CliRunner

from stackweight.cli.app import app as cli


class Memory(KeyringBackend):
    """A keyring for one test."""

    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.kept: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.kept.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.kept[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        del self.kept[(service, username)]


@pytest.fixture(autouse=True)
def own_keyring() -> Iterator[Memory]:
    before, found = keyring.get_keyring(), Memory()
    keyring.set_keyring(found)
    yield found
    keyring.set_keyring(before)


@pytest.fixture(autouse=True)
def impatient(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ask every tenth of a second; the pauses are the server's advice, not its rule."""
    monkeypatch.setattr("stackweight.cli.signin_flow._LONGEST", 0.1)


@dataclass
class Laptop:
    """Somebody's folder and terminal."""

    repo: Repo
    url: str
    folder: Path

    async def run(self, *args: str, ok: bool = True) -> Result:
        """Run a command beside the server, then the jobs it left."""
        env = {
            "STACKWEIGHT_AGENT_CONFIG": str(self.folder.parent / "config" / "agent.toml"),
            "COLUMNS": "200",
        }
        runner = CliRunner(env=env)
        found = await asyncio.to_thread(runner.invoke, cli, [*args, "-C", str(self.folder)])
        if found.exception is not None and not isinstance(found.exception, SystemExit):
            raise found.exception
        assert (found.exit_code == 0) is ok, found.output
        await run_jobs(self.repo.app)
        return found

    async def sign_in(
        self, actor: Any, *args: str, approve: bool = True, changes: bool = False
    ) -> Result:
        """Run ``login`` while a person types the code it shows into the web app."""
        seen: list[str] = []

        async def person() -> None:
            shown = self.folder.parent / "shown"
            while not shown.exists() or "code there" not in shown.read_text():
                await asyncio.sleep(0.02)
            match = re.search(r"code there:\s+(\S+)", shown.read_text())
            assert match is not None
            seen.append(match[1])
            async with client_for(self.repo.app, actor) as http:
                done = await http.post(
                    "/api/v1/auth/device/decide",
                    json={
                        "user_code": match[1],
                        "approve": approve,
                        "allow_changes": approve and changes,
                    },
                )
            assert done.status_code == 204, done.text

        login = self.run("login", self.url, "--allow-http", "--code", *args, ok=approve)
        found, _ = await asyncio.gather(login, person())
        (self.folder.parent / "shown").unlink()
        return found


@pytest.fixture
async def laptop(
    repo: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Laptop]:
    folder = tmp_path / "laptop" / "shop"
    folder.mkdir(parents=True)
    # What a person sees at once, a test only gets when the command has ended: note it down.
    from stackweight.cli import signin_cmd

    real = signin_cmd.typer.echo

    def echo(message: object = None, **kwargs: Any) -> None:
        with (folder.parent / "shown").open("a") as out:
            out.write(f"{message}\n")
        real(message, **kwargs)

    monkeypatch.setattr(signin_cmd, "typer", _With(signin_cmd.typer, echo))
    async with serving(repo.app) as url:
        found = Laptop(repo, url, folder)
        (folder / ".stackweight").mkdir()
        (folder / ".stackweight" / "project").write_text(
            f'name = "shop"\nserver = "{url}"\nproject_id = "{repo.project.id}"\n'
        )
        yield found


class _With:
    """``typer`` with another ``echo``."""

    def __init__(self, real: Any, echo: Any) -> None:
        self._real, self.echo = real, echo

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


async def test_from_a_code_to_a_push_and_out_again(laptop: Laptop, own_keyring: Memory) -> None:
    editor = laptop.repo.world.editor
    signed = await laptop.sign_in(editor, "--name", "ana's laptop")
    assert signed.stdout == "Signed in as editor.\n"
    ((where, kept),) = own_keyring.kept.items()
    assert where == ("stackweight", laptop.url)
    assert kept not in signed.output
    who = json.loads((await laptop.run("whoami", "--json")).stdout)
    assert (who["user"], who["key_name"], who["kind"]) == ("editor", "ana's laptop", "person")
    # The key now pushes as the person, with the way to the server remembered from signing in.
    (laptop.folder / "main.tf").write_text(code(server()))
    (laptop.folder / ".stackweight" / "load").write_text(LOAD)
    pushed = await laptop.run("push", "-m", "Start")
    assert "Sent as #1 on main." in pushed.stdout
    (scan,) = await laptop.repo.get("scans")
    assert scan["author"] == {"name": "editor", "kind": "user"}
    out = await laptop.run("logout", laptop.url)
    assert out.stdout == f"Signed out of {laptop.url}.\n"
    assert own_keyring.kept == {}
    async with client_for(laptop.repo.app, editor) as http:
        (key,) = (await http.get("/api/v1/auth/agent-keys")).json()
    assert key["revoked_at"] is not None
    (laptop.folder / "main.tf").write_text(code(server(size="t3.small")))
    later = await laptop.run("push", "-m", "Bigger")
    assert "It goes to the server with the next push." in later.stdout
    assert f"You are not signed in to {laptop.url}." in later.stderr


async def test_signing_in_twice_leaves_one_key(laptop: Laptop) -> None:
    editor = laptop.repo.world.editor
    await laptop.sign_in(editor)
    await laptop.sign_in(editor)
    async with client_for(laptop.repo.app, editor) as http:
        keys = (await http.get("/api/v1/auth/agent-keys")).json()
    assert [k["revoked_at"] is None for k in keys] == [True, False]


async def test_a_refusal_and_a_key_taken_back(laptop: Laptop) -> None:
    editor = laptop.repo.world.editor
    refused = await laptop.sign_in(editor, approve=False)
    assert refused.exit_code == 3
    assert "the sign-in was refused in the browser" in refused.stderr
    await laptop.sign_in(editor)
    async with client_for(laptop.repo.app, editor) as http:
        (key,) = [
            k for k in (await http.get("/api/v1/auth/agent-keys")).json() if not k["revoked_at"]
        ]
        await http.delete(f"/api/v1/auth/agent-keys/{key['id']}")
    ended = await laptop.run("whoami", ok=False)
    assert "doesn't accept this key" in ended.stderr
    # Signing out still works when the server has ended the key already.
    assert (await laptop.run("logout")).stdout == f"Signed out of {laptop.url}.\n"


async def _two_deployments(laptop: Laptop, actor: Any, *args: str, **how: Any) -> None:
    await laptop.sign_in(actor, *args, **how)
    for name in ("infra", "staging"):
        (laptop.folder / name).mkdir()
        (laptop.folder / name / "main.tf").write_text(code(server(name)))
    await laptop.run("push", "-m", "Start")


async def test_what_a_key_may_not_change_is_kept_here(laptop: Laptop) -> None:
    await _two_deployments(laptop, laptop.repo.world.maintainer)
    done = await laptop.run("project", "deployment", "staging", "--copy")
    assert done.stdout == "staging is a copy now.\n"
    assert "note: the server was not told" in done.stderr
    assert "Sign in for it with stackweight login --allow-changes" in done.stderr
    assert 'role = "copy"' in (laptop.folder / ".stackweight" / "project").read_text()
    renamed = await laptop.run("project", "rename", "Shop", ok=False)
    assert renamed.exit_code == 3
    assert "stackweight login --allow-changes" in renamed.stderr
    live = await laptop.run("live", "1", ok=False)
    assert "stackweight login --allow-changes" in live.stderr
    assert 'name = "shop"' in (laptop.folder / ".stackweight" / "project").read_text()


async def test_a_project_is_changed_from_the_terminal(laptop: Laptop) -> None:
    await _two_deployments(laptop, laptop.repo.world.maintainer, "--allow-changes", changes=True)
    done = await laptop.run("define", "--copy", "staging")
    assert done.stdout.startswith("staging is a copy: it gets a total of its own.\n")
    assert "The server knows it too." in done.stdout
    there = await laptop.repo.get("deployments")
    assert there["settings"]["roles"] == {"staging": "copy"}
    assert {d["name"]: d["role"] for d in there["deployments"]} == {
        "base": "live",
        "staging": "copy",
    }
    same = await laptop.run("project", "deployment", "staging", "--copy")
    assert "The server knows it too." not in same.stdout
    await laptop.run("project", "deployment", "staging", "--live", "--first")
    settings = (await laptop.repo.get("deployments"))["settings"]
    assert settings["roles"] == {"staging": "live"}
    assert settings["order"] == ["staging", "base"]
    assert (await laptop.run("project", "rename", "Photo  shop")).stdout == (
        "shop is called Photo shop now.\n"
    )
    assert (await laptop.repo.get(f"/api/v1/projects/{laptop.repo.project.id}"))["name"] == (
        "Photo shop"
    )
    await laptop.run("project", "deployment", "staging", "--rename", "trial")
    settings = (await laptop.repo.get("deployments"))["settings"]
    assert settings["names"] == {"terraform:staging": "trial"}
    assert (await laptop.run("live", "1")).stdout == "#1 is live now.\n"
    assert (await laptop.repo.get("tags"))[0]["name"] == "live"
    await laptop.run("live", "--clear")
    assert await laptop.repo.get("tags") == []
    # The log names the person, not only the key.
    async with client_for(laptop.repo.app, laptop.repo.world.owner) as http:
        audit = await http.get(f"/api/v1/orgs/{laptop.repo.world.org.id}/audit")
    changed = {
        e["action"]: e["actor_email"] for e in audit.json() if e["actor_type"] == "agent_key"
    }
    assert changed["project.updated"] == "maintainer@example.com"
    assert changed["project.deployments.updated"] == "maintainer@example.com"
    shown = (await laptop.run("project", "show")).stdout
    assert shown.startswith("Photo shop\n")
    assert "staging" in shown


async def test_changes_have_to_be_allowed_and_the_role_has_to_let_them(laptop: Laptop) -> None:
    left_empty = await laptop.sign_in(laptop.repo.world.maintainer, "--allow-changes")
    assert "note: it may not change projects" in left_empty.stderr
    allowed = await laptop.sign_in(laptop.repo.world.maintainer, "--allow-changes", changes=True)
    assert "This terminal may change projects, where you may." in allowed.stdout
    assert "change projects" in (await laptop.run("whoami")).stdout
    # Signing in again without asking takes the right away with the old key.
    await laptop.sign_in(laptop.repo.world.maintainer)
    assert "change projects" not in (await laptop.run("whoami")).stdout
    both = await laptop.run(
        "login", laptop.url, "--allow-http", "--key", "--allow-changes", ok=False
    )
    assert "can't change projects" in both.stderr


async def test_an_earlier_load_comes_back(laptop: Laptop) -> None:
    await laptop.sign_in(laptop.repo.world.editor)
    load = laptop.folder / ".stackweight" / "load"
    (laptop.folder / "main.tf").write_text(code(server()))
    load.write_text(LOAD)
    await laptop.run("push", "-m", "Start")
    load.write_text(LOAD.replace("value: 100", "value: 400"))
    await laptop.run("push", "-m", "Four times the users")
    listed = (await laptop.run("project", "load")).stdout.splitlines()
    assert [line.split()[0] for line in listed] == ["load@2", "load@1"]
    assert "Four times the users" in listed[0]
    back = await laptop.run("project", "load", "--restore", "1")
    assert back.stdout == ".stackweight/load is load@1 again.   Next: stackweight push\n"
    assert load.read_text() == LOAD
    missing = await laptop.run("project", "load", "--restore", "9", ok=False)
    assert "there is no load@9 (there are: 1 to 2)" in missing.stderr


async def test_a_build_with_nothing_but_a_checkout_and_a_key(
    laptop: Laptop, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv("STACKWEIGHT_AGENT_URL", laptop.url)
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", laptop.repo.token)
    project = laptop.folder / ".stackweight" / "project"
    project.write_text(project.read_text() + "allow_http = true\n")
    (laptop.folder / "main.tf").write_text(code(server()))
    (laptop.folder / ".stackweight" / "load").write_text(LOAD)
    first = json.loads((await laptop.run("push", "--ci", "-m", "Start")).stdout)
    assert (first["saved"]["number"], first["saved"]["sent"]) == (1, True)

    # Another job: the files of the pull request, and no history.
    shutil.rmtree(laptop.folder / ".stackweight" / "history")
    # A size nobody has a price for costs no known amount, which is not the same as nothing.
    (laptop.folder / "main.tf").write_text(code(server(size="m5.4xlarge")))
    odd = await laptop.run("scan", "--ci", "--fail-if", "cost>+10%", ok=False)
    assert "cost>+10%: the cost is not known" in odd.stderr
    (laptop.folder / "main.tf").write_text(code(server(size="t3.medium")))
    note = tmp_path / "change.md"
    limits = ("--fail-if", "cost>+10%", "--markdown", str(note))
    over = await laptop.run("scan", "--ci", *limits, ok=False)
    assert over.exit_code == 5, over.output
    data = json.loads(over.stdout)
    assert (data["since"], data["priced"]) == ("#1", True)
    assert data["limits_passed"][0].startswith("cost>+10%: $")
    text = note.read_text()
    assert text.startswith("### Cost and load: $")
    assert "t3.medium" in text
    stopped = await laptop.run("push", "--ci", *limits, ok=False)
    assert json.loads(stopped.stdout)["saved"] is None
    assert len(await laptop.repo.get("scans")) == 1


async def test_a_key_that_may_only_send_does_not_pass_a_limit(
    laptop: Laptop, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = await agent_token(laptop.repo.app, laptop.repo.project)
    monkeypatch.setenv("STACKWEIGHT_AGENT_URL", laptop.url)
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", token)
    project = laptop.folder / ".stackweight" / "project"
    project.write_text(project.read_text() + "allow_http = true\n")
    (laptop.folder / "main.tf").write_text(code(server()))
    stopped = await laptop.run("scan", "--ci", "--fail-if", "cost>+10%", ok=False)
    assert stopped.exit_code == 3, stopped.output
