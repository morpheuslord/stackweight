"""Signing in: where keys are kept, where one may be sent, and what the commands say."""

import json
import os
import shutil
import stat
import webbrowser
from collections.abc import Callable, Iterator
from pathlib import Path

import certifi
import httpx
import keyring
import pytest
from click.testing import Result
from keyring.backend import KeyringBackend
from keyring.backends import fail
from typer.testing import CliRunner

from stackweight.cli import repo_setup, signin, signin_cmd, signin_flow
from stackweight.cli.agent_config import AgentConfigError
from stackweight.cli.app import app
from stackweight.cli.signin import SignedIn, credentials_for, forget, plain_url, remember_key
from stackweight.repo.errors import BadProject
from stackweight.repo.project import Project

URL = "https://sw.example.com"
KEY = "swk_abc123_" + "s" * 32
OTHER = "swk_def456_" + "t" * 32


class Memory(KeyringBackend):
    """A keyring that forgets everything with the test."""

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
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A configuration folder and a keyring of this test's own."""
    for name in ("KEY", "KEY_FILE", "URL", "PROJECT", "CA_BUNDLE"):
        monkeypatch.delenv(f"STACKWEIGHT_AGENT_{name}", raising=False)
    monkeypatch.setenv("STACKWEIGHT_AGENT_CONFIG", str(tmp_path / "config" / "agent.toml"))
    monkeypatch.chdir(tmp_path)
    before = keyring.get_keyring()
    keyring.set_keyring(Memory())
    yield tmp_path / "config"
    keyring.set_keyring(before)


def run(*args: str, given: str | None = None) -> Result:
    return CliRunner().invoke(app, list(args), input=given)


# -- addresses and keys ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "url"),
    [
        ("sw.example.com", URL),
        ("https://SW.Example.com:443/", URL),
        (" https://sw.example.com/base/ ", f"{URL}/base"),
        ("http://127.0.0.1:8000", "http://127.0.0.1:8000"),
        ("https://[::1]:8443", "https://[::1]:8443"),
    ],
)
def test_an_address_has_one_form(given: str, url: str) -> None:
    assert plain_url(given) == url


@pytest.mark.parametrize(
    "given",
    [
        *("", "ftp://x", "https://", "https://u:p@x.com", "https://x.com/?a=1"),
        *("https://x.com:99999", "https://x .com", "https://x.com/\x1b[2J"),
    ],
)
def test_what_is_no_address(given: str) -> None:
    with pytest.raises(AgentConfigError):
        plain_url(given)


def test_a_key_is_kept_for_its_server_only(home: Path) -> None:
    remember_key(URL, KEY, SignedIn(user="CJ"))
    remember_key("https://other.example.com", OTHER, SignedIn(user="CJ"))
    found = credentials_for(f"{URL}/")
    assert found is not None
    assert (found.key, found.source) == (KEY, "operating system keyring")
    assert KEY not in repr(found)
    assert credentials_for("https://evil.example.com") is None
    assert KEY not in "".join(p.read_text() for p in home.rglob("*") if p.is_file())
    forget(URL)
    assert credentials_for(URL) is None
    assert signin.servers().last == "https://other.example.com"


def test_a_key_file_is_for_its_owner_only(home: Path) -> None:
    path = home / "keys" / "one"
    remember_key(URL, KEY, SignedIn(user="CJ", key_file=str(path)))
    assert path.read_text() == f"{KEY}\n"
    found = credentials_for(URL)
    assert found is not None
    assert found.source == f"file {path}"
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        path.chmod(0o644)
        with pytest.raises(AgentConfigError, match="others can read the key file"):
            credentials_for(URL)
    forget(URL)
    assert not path.exists()


def test_a_key_of_the_environment_goes_where_the_environment_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    with pytest.raises(AgentConfigError, match="not for which server") as raised:
        credentials_for("https://evil.example.com")
    assert KEY not in str(raised.value)
    monkeypatch.setenv("STACKWEIGHT_AGENT_URL", f"{URL}/")
    assert credentials_for("https://evil.example.com") is None
    found = credentials_for(URL)
    assert found is not None
    assert found.source == "environment variable STACKWEIGHT_AGENT_KEY"


def test_a_key_file_of_the_environment_may_be_shared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "secret").write_text(f"{KEY}\n")  # GitLab writes it readable by all
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY_FILE", str(tmp_path / "secret"))
    monkeypatch.setenv("STACKWEIGHT_AGENT_URL", URL)
    found = credentials_for(URL)
    assert found is not None
    assert found.key == KEY


def test_a_damaged_list_of_servers_is_no_reason_to_stop(home: Path) -> None:
    home.mkdir()
    (home / "servers.json").write_text("{")
    assert credentials_for(URL) is None
    remember_key(URL, KEY, SignedIn(user="CJ"))
    assert signin.servers().servers[URL].user == "CJ"


# -- the commands ------------------------------------------------------------------------------


class Server:
    """Answers like the sign-in endpoints; ``decisions`` are its answers to each ask."""

    def __init__(self, decisions: list[int] | None = None) -> None:
        self.decisions = decisions or [202, 200]
        self.calls: list[str] = []
        self.keys = {KEY: "CJ", OTHER: "CJ"}
        self.next = KEY
        self.verify_url = f"{URL}/activate"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(f"{request.method} {request.url.path}")
        path = request.url.path.removeprefix("/api/v1")
        if path == "/auth/device":
            return httpx.Response(
                201,
                json={
                    "device_code": "d" * 40,
                    "user_code": "BCDF-2345",
                    "verify_url": self.verify_url,
                    "interval": 5,
                    "expires_in": 600,
                },
            )
        if path == "/auth/device/token":
            status = self.decisions.pop(0) if self.decisions else 200
            if status == 0:
                raise httpx.ConnectError("no route")
            body = {
                "key": self.next,
                "key_id": f"id-{self.next[4:7]}",
                "expires_at": "2027-03-25T00:00:00Z",
                "user": self.keys[self.next],
                "scopes": [],
                "projects": [],
            }
            return httpx.Response(status, json=body if status == 200 else {})
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if token not in self.keys:
            return httpx.Response(401, json={})
        if request.method == "DELETE":
            del self.keys[token]
            return httpx.Response(204)
        owner = {
            "user": self.keys[token],
            "key_id": f"id-{token[4:7]}",
            "key_name": "laptop",
            "expires_at": "2027-03-25T00:00:00Z",
            "scopes": ["history.write", "results.read", "scan.submit"],
        }
        if self.keys[token] == "":
            owner |= {"user": None, "project_id": "p", "project_name": "Shop"}
        return httpx.Response(200, json=owner)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Server:
    """A server at :data:`URL`, reached without waiting."""
    found = Server()
    real: Callable[..., httpx.Client] = httpx.Client
    monkeypatch.setattr(
        signin_flow.httpx,
        "Client",
        lambda **kw: real(**kw | {"transport": httpx.MockTransport(found)}),
    )
    monkeypatch.setattr(signin_flow.time, "sleep", lambda _: None)
    return found


def test_signing_in_in_the_browser(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(signin_cmd, "_can_open", lambda: True)
    monkeypatch.setattr(signin_cmd.webbrowser, "open", lambda url: opened.append(url) or True)
    server.decisions = [202, 429, 502, 0, 200]
    result = run("login", URL)
    assert result.exit_code == 0, result.output
    assert result.stdout == "Signed in as CJ.\n"
    assert "Type this code there:   BCDF-2345" in result.stderr
    assert opened == [f"{URL}/activate"]
    assert KEY not in result.output
    assert credentials_for(URL) is not None


def test_a_page_of_another_server_is_shown_and_not_opened(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(signin_cmd, "_can_open", lambda: True)
    monkeypatch.setattr(signin_cmd.webbrowser, "open", lambda _: pytest.fail("opened"))
    server.verify_url = "https://elsewhere.example.com/activate"
    result = run("login", URL)
    assert "Open https://elsewhere.example.com/activate" in result.stderr


def test_signing_in_again_ends_the_key_before(server: Server) -> None:
    assert run("login", URL, "--code").exit_code == 0
    server.next = OTHER
    assert run("login", "--code").exit_code == 0  # the same server as last time
    found = credentials_for(URL)
    assert found is not None
    assert found.key == OTHER
    assert list(server.keys) == [OTHER]
    out = run("logout")
    assert out.stdout == f"Signed out of {URL}.\n"
    assert server.keys == {}
    assert credentials_for(URL) is None
    assert run("logout", URL).stdout == f"You aren't signed in to {URL}.\n"


@pytest.mark.parametrize(
    ("decisions", "message"),
    [
        ([202, 403], "the sign-in was refused in the browser"),
        ([410], "nobody typed the code in time"),
        ([0] * 9, "cannot reach the server: no route"),
        ([404], "is this a Stackweight server?"),
    ],
)
def test_a_sign_in_that_does_not_work_out(
    server: Server, decisions: list[int], message: str
) -> None:
    server.decisions = decisions
    result = run("login", URL)
    assert result.exit_code == 3
    assert message in result.stderr
    assert credentials_for(URL) is None


def test_a_project_key_comes_from_a_pipe_and_is_not_ended(server: Server) -> None:
    server.keys[KEY] = ""
    result = run("login", URL, "--key", given=f"{KEY}\n")
    assert result.stdout == "Signed in with a key for the project Shop.\n", result.output
    assert run("whoami").stdout.startswith("The project Shop\n")
    run("logout")
    assert KEY in server.keys
    wrong = run("login", URL, "--key", given="hunter2\n")
    assert wrong.exit_code == 2
    assert "hunter2" not in wrong.output


def test_without_a_keyring_a_file_has_to_be_wanted(server: Server, home: Path) -> None:
    keyring.set_keyring(fail.Keyring())
    result = run("login", URL)
    assert result.exit_code == 2
    assert "--key-file" in result.stderr
    assert server.calls == []  # nothing was asked of anybody
    file = home / "keys" / "sw.example.com"
    assert run("login", URL, "--key-file", str(file)).exit_code == 0
    assert file.read_text().strip() == KEY
    assert f"Kept in  file {file}" in run("whoami").stdout


def test_who_am_i(server: Server) -> None:
    missing = run("whoami", URL)
    assert missing.exit_code == 2
    assert f"Sign in with stackweight login {URL}" in missing.stderr
    run("login", URL)
    out = run("whoami").stdout
    assert out.splitlines() == [
        "CJ",
        f"  Server   {URL}",
        "  Key      laptop, until 2027-03-25",
        "  Kept in  operating system keyring",
        "  May      change branches and tags, read results, push scans",
    ]
    data = json.loads(run("whoami", "--json").stdout)
    assert (data["user"], data["server"], data["kind"]) == ("CJ", URL, "person")
    assert KEY not in json.dumps(data)
    assert run("whoami", "--all").stdout == f"{URL}   CJ, until 2027-03-25\n"
    server.keys.clear()
    ended = run("whoami")
    assert ended.exit_code == 3
    assert "doesn't accept this key" in ended.stderr
    assert "Sign in again" in ended.stderr


def test_the_project_says_which_server_and_plain_http_is_for_this_machine(
    server: Server, tmp_path: Path
) -> None:
    (tmp_path / ".stackweight").mkdir()
    (tmp_path / ".stackweight" / "project").write_text(f'name = "x"\nserver = "{URL}"\n')
    assert run("login").stdout == "Signed in as CJ.\n"
    assert "must use https" in run("login", "http://sw.example.com").stderr
    assert "only applies to localhost" in run("login", "http://x.com", "--allow-http").stderr
    assert "which server?" in run("login", "-C", str(tmp_path.parent)).stderr or server.calls
    assert run("login", "http://127.0.0.1:9", "--allow-http").exit_code == 0


def test_a_folder_is_connected_the_way_the_server_was_reached_when_signing_in(
    server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    authority = tmp_path / "ca.pem"
    shutil.copy(certifi.where(), authority)
    assert run("login", URL, "--ca-bundle", str(authority)).exit_code == 0
    asked: list[Project] = []

    def of(project: Project, _key: str) -> None:
        asked.append(project)
        raise BadProject("far enough")

    monkeypatch.setattr(repo_setup.Remote, "of", of)
    folder = tmp_path / "shop"
    folder.mkdir()
    for command in (["remote", URL, "-C", str(folder)], ["clone", "shop", str(tmp_path / "two")]):
        assert "far enough" in run(*command).stderr
    assert [p.ca_bundle for p in asked] == [str(authority)] * 2
    # A path on this machine is nothing for a file that others get with git.
    assert "ca_bundle" not in (folder / ".stackweight" / "project").read_text()


def test_a_name_from_the_server_cannot_drive_the_terminal(server: Server) -> None:
    server.keys[KEY] = "C\x1b[2JJ\n"
    assert run("login", URL).stdout == "Signed in as C [2JJ.\n"


def test_no_test_opens_a_real_browser() -> None:
    """On Windows and macOS each test that signs in would open a tab for the person at it."""
    assert webbrowser.open.__module__ != "webbrowser"
