"""``stackweight agent``: configuration, key handling, the HTTP client and the commands."""

import gzip
import json
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import CliRunner

from stackweight.cli import agent_client, agent_config
from stackweight.cli.agent_client import (
    USER_AGENT,
    AgentClient,
    AgentError,
    encode_payload,
)
from stackweight.cli.agent_config import (
    AgentConfig,
    AgentConfigError,
    KeySource,
    find_key,
    resolve_config,
    resolve_key,
    save_config,
)
from stackweight.cli.app import app
from stackweight.models.parsed_stack import ParsedStack

FIX = Path(__file__).parents[1] / "fixtures" / "stacks" / "terraform"
URL = "https://sw.example.test"
PROJECT = "0193f5a2-7c4e-7a10-8000-000000000001"
SCAN = "0193f5a2-7c4e-7a10-8000-0000000000aa"
KEY = "swk_abc123_EXAMPLEEXAMPLEEXAMPLE"  # gitleaks:allow - made-up test token
KEY_2 = "swk_abc123_KEYRINGKEYRINGKEYRING"  # gitleaks:allow - made-up test token
SUBMIT = f"{URL}/api/v1/projects/{PROJECT}/scans/agent"
WHOAMI = f"{URL}/api/v1/agent/whoami"
MARKER = "zq7SECRETMARKERx91"
MAIN_TF = (
    f"# {MARKER} must never leave the machine\n"
    'provider "aws" {\n  region = "us-east-1"\n}\n'
    'resource "aws_sqs_queue" "q" {\n  name = "orders"\n}\n'
)


class FakeKeyring:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service_name: str, username: str) -> str | None:
        return self.store.get((service_name, username))

    def set_password(self, service_name: str, username: str, password: str) -> None:
        self.store[(service_name, username)] = password


class BrokenKeyring(FakeKeyring):
    def get_password(self, service_name: str, username: str) -> str | None:
        raise RuntimeError("no backend")

    def set_password(self, service_name: str, username: str, password: str) -> None:
        raise RuntimeError("no backend")


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeKeyring:
    """Point the config at a temporary file, swap the keyring, never sleep, clear env."""
    for name in (
        "STACKWEIGHT_AGENT_KEY",
        "STACKWEIGHT_AGENT_KEY_FILE",
        "STACKWEIGHT_AGENT_URL",
        "STACKWEIGHT_AGENT_PROJECT",
        "STACKWEIGHT_AGENT_CA_BUNDLE",
        "CI",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("STACKWEIGHT_AGENT_CONFIG", str(tmp_path / "cfg" / "agent.toml"))
    fake = FakeKeyring()
    monkeypatch.setattr(agent_config, "_keyring", lambda: fake)
    monkeypatch.setattr(agent_client.time, "sleep", lambda _s: None)
    return fake


def cfg(url: str = URL, **kw: object) -> AgentConfig:
    return AgentConfig.model_validate({"url": url, "project_id": PROJECT, **kw})


def run(*args: str, input: str | None = None):
    return CliRunner().invoke(app, ["agent", *args], input=input)


def stack_dir(tmp_path: Path) -> Path:
    root = tmp_path / "stack"
    root.mkdir(parents=True)
    (root / "main.tf").write_text(MAIN_TF)
    return root


WEB = f"{URL}/acme/p/dating-app/scans/{SCAN}"


def accepted(web_url: str | None = WEB) -> httpx.Response:
    body: dict[str, object] = {"id": SCAN, "status": "queued", "extra": 1}
    if web_url is not None:
        body["web_url"] = web_url
    return httpx.Response(202, json=body)


def whoami_body(expires: datetime | None = None) -> dict[str, str]:
    when = expires or datetime.now(UTC) + timedelta(days=60)
    return {
        "project_id": PROJECT,
        "project_name": "dating app",
        "key_id": "0193f5a2-7c4e-7a10-8000-0000000000bb",
        "key_name": "ci",
        "expires_at": when.isoformat(),
    }


def parsed(tmp_path: Path) -> ParsedStack:
    from stackweight.cli.parse_cmd import parse_path
    from stackweight.parsers.base import ParseOptions

    return parse_path(stack_dir(tmp_path), ParseOptions())


# --- configuration and keys ---------------------------------------------------------------


def test_key_never_written_to_config(tmp_path: Path, isolated: FakeKeyring) -> None:
    r = run("login", "--url", URL, "--project", PROJECT, "--store-key", input=f"{KEY}\n")
    assert r.exit_code == 0, r.output
    text = (tmp_path / "cfg" / "agent.toml").read_text()
    assert KEY not in text
    assert "swk_" not in text
    assert f'url = "{URL}"' in text
    assert isolated.store[("stackweight", URL)] == KEY
    assert KEY not in r.output


def test_config_file_is_private(tmp_path: Path) -> None:
    path = tmp_path / "deep" / "agent.toml"
    save_config(cfg(ca_bundle=tmp_path / "ca.pem"), path)
    assert path.stat().st_mode & 0o077 == 0
    assert resolve_config(path=path).ca_bundle == tmp_path / "ca.pem"


def test_login_store_key_reuses_saved_url(tmp_path: Path, isolated: FakeKeyring) -> None:
    assert run("login", "--url", URL, "--project", PROJECT).exit_code == 0
    r = run("login", "--store-key", input=f"{KEY}\n")
    assert r.exit_code == 0, r.output
    assert isolated.store[("stackweight", URL)] == KEY


def test_login_rejects_badly_formed_key(isolated: FakeKeyring) -> None:
    r = run("login", "--url", URL, "--project", PROJECT, "--store-key", input="hunter2\n")
    assert r.exit_code == 2
    assert "hunter2" not in r.output
    assert isolated.store == {}


def test_login_reports_broken_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_config, "_keyring", BrokenKeyring)
    r = run("login", "--url", URL, "--project", PROJECT, "--store-key", input=f"{KEY}\n")
    assert r.exit_code == 2
    assert "cannot store the key in the keyring (RuntimeError)" in r.output
    assert KEY not in r.output


def test_config_file_with_key_entry_refused(tmp_path: Path) -> None:
    path = tmp_path / "agent.toml"
    path.write_text(f'url = "{URL}"\nproject_id = "{PROJECT}"\nkey = "{KEY}"\n')
    with pytest.raises(AgentConfigError, match="contains a key entry") as err:
        resolve_config(path=path)
    assert KEY not in str(err.value)


def test_config_file_must_be_toml(tmp_path: Path) -> None:
    path = tmp_path / "agent.toml"
    path.write_text("url = \n")
    with pytest.raises(AgentConfigError, match="not valid TOML"):
        resolve_config(path=path)


def test_flags_win_over_env_and_env_over_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "agent.toml"
    save_config(cfg("https://file.example.test"), path)
    assert resolve_config(path=path).base_url == "https://file.example.test"
    monkeypatch.setenv("STACKWEIGHT_AGENT_URL", "https://env.example.test")
    assert resolve_config(path=path).base_url == "https://env.example.test"
    assert resolve_config(url="https://flag.example.test", path=path).base_url == (
        "https://flag.example.test"
    )


def test_missing_url_and_project_are_explained(tmp_path: Path) -> None:
    path = tmp_path / "none.toml"
    with pytest.raises(AgentConfigError, match="no server URL"):
        resolve_config(path=path)
    with pytest.raises(AgentConfigError, match="no project"):
        resolve_config(url=URL, path=path)
    with pytest.raises(AgentConfigError, match="project id must be a UUID"):
        resolve_config(url=URL, project_id="../../admin", path=path)


def test_env_key_wins_over_keyring(isolated: FakeKeyring, monkeypatch: pytest.MonkeyPatch) -> None:
    isolated.store[("stackweight", URL)] = KEY_2
    assert find_key(cfg(), interactive=False) == (KEY_2, KeySource.KEYRING)
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    assert resolve_key(cfg(), interactive=False) == KEY


def test_key_file_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key_file = tmp_path / "key"
    key_file.write_text(f"{KEY}\n")
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY_FILE", str(key_file))
    assert find_key(cfg(), interactive=False) == (KEY, KeySource.FILE)
    key_file.write_text("x" * 5000)
    with pytest.raises(AgentConfigError, match="too large"):
        find_key(cfg(), interactive=False)
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY_FILE", str(tmp_path / "missing"))
    with pytest.raises(AgentConfigError, match="cannot read the key file"):
        find_key(cfg(), interactive=False)


def test_no_key_without_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_config, "_keyring", BrokenKeyring)
    with pytest.raises(AgentConfigError, match="no agent key"):
        resolve_key(cfg(), interactive=False)


def test_bad_env_key_is_not_echoed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", "not-a-key-s3cr3t")
    with pytest.raises(AgentConfigError) as err:
        resolve_key(cfg(), interactive=False)
    assert "s3cr3t" not in str(err.value)


def test_http_url_refused_without_flag() -> None:
    with pytest.raises(AgentConfigError, match="must use https"):
        AgentClient(cfg("http://sw.example.test"), KEY)
    with pytest.raises(AgentConfigError, match="only applies to localhost"):
        AgentClient(cfg("http://sw.example.test", allow_http=True), KEY)
    for local in ("http://localhost:8000", "http://127.0.0.1:8000", "http://[::1]:8000"):
        AgentClient(cfg(local, allow_http=True), KEY).close()


def test_url_with_credentials_or_query_refused() -> None:
    with pytest.raises(AgentConfigError, match="user name or password"):
        AgentClient(cfg("https://u:p@sw.example.test"), KEY)
    with pytest.raises(AgentConfigError, match="query string"):
        AgentClient(cfg("https://sw.example.test/?a=1"), KEY)


# --- client ---------------------------------------------------------------------------------


@respx.mock
def test_submit_sends_gzip_with_plain_headers(tmp_path: Path) -> None:
    route = respx.post(SUBMIT).mock(return_value=accepted())
    with AgentClient(cfg(), KEY) as client:
        result = client.submit(parsed(tmp_path))
    request = route.calls.last.request
    assert request.headers["User-Agent"] == USER_AGENT
    assert USER_AGENT.startswith("stackweight/")
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert request.headers["Content-Type"] == "application/gzip"
    body = json.loads(gzip.decompress(request.content))
    assert ParsedStack.model_validate(body).schema_version == "1.0"
    assert result.scan_id == SCAN
    assert result.scan_url == f"{URL}/api/v1/scans/{SCAN}"
    assert result.web_url == WEB


def test_payload_is_reproducible(tmp_path: Path) -> None:
    stack = parsed(tmp_path)
    assert encode_payload(stack) == encode_payload(stack)


@respx.mock
def test_retries_on_503_not_on_401(tmp_path: Path) -> None:
    sleeps: list[float] = []
    route = respx.post(SUBMIT).mock(
        side_effect=[httpx.Response(503), httpx.Response(502), accepted()]
    )
    with AgentClient(cfg(), KEY, sleep=sleeps.append) as client:
        assert client.submit(parsed(tmp_path / "a")).scan_id == SCAN
    assert route.call_count == 3
    assert 1.0 <= sleeps[0] < 1.5
    assert 2.0 <= sleeps[1] < 2.5

    refused = respx.get(WHOAMI).mock(
        return_value=httpx.Response(401, json={"title": "Unauthorized", "detail": "bad key"})
    )
    with AgentClient(cfg(), KEY, sleep=sleeps.append) as client, pytest.raises(AgentError) as e:
        client.whoami()
    assert refused.call_count == 1
    assert e.value.status == 401
    assert "refused" in str(e.value)
    assert "bad key" in str(e.value)


@respx.mock
def test_gives_up_after_three_retries(tmp_path: Path) -> None:
    route = respx.get(WHOAMI).mock(return_value=httpx.Response(504))
    with AgentClient(cfg(), KEY, sleep=lambda _s: None) as client, pytest.raises(AgentError):
        client.whoami()
    assert route.call_count == 4


@respx.mock
def test_retry_after_is_honoured_and_bounded(tmp_path: Path) -> None:
    sleeps: list[float] = []
    when = format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)
    respx.get(WHOAMI).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(503, headers={"Retry-After": when}),
            httpx.Response(200, json=whoami_body()),
        ]
    )
    with AgentClient(cfg(), KEY, sleep=sleeps.append) as client:
        assert client.whoami().key_name == "ci"
    assert sleeps[0] == 7.0
    assert 20 < sleeps[1] <= 30

    long_wait = respx.post(SUBMIT).mock(
        return_value=httpx.Response(429, headers={"Retry-After": "3600"})
    )
    with AgentClient(cfg(), KEY, sleep=sleeps.append) as client, pytest.raises(AgentError) as e:
        client.submit(parsed(tmp_path))
    assert long_wait.call_count == 1
    assert "try again in 3600 seconds" in str(e.value)


@respx.mock
def test_unreadable_retry_after_falls_back_to_backoff() -> None:
    sleeps: list[float] = []
    respx.get(WHOAMI).mock(
        side_effect=[
            httpx.Response(503, headers={"Retry-After": "soon"}),
            httpx.Response(200, json=whoami_body()),
        ]
    )
    with AgentClient(cfg(), KEY, sleep=sleeps.append) as client:
        client.whoami()
    assert 1.0 <= sleeps[0] < 1.5


@respx.mock
def test_connection_errors_are_retried(tmp_path: Path) -> None:
    route = respx.post(SUBMIT).mock(side_effect=[httpx.ConnectError("refused"), accepted()])
    with AgentClient(cfg(), KEY, sleep=lambda _s: None) as client:
        client.submit(parsed(tmp_path))
    assert route.call_count == 2


@respx.mock
def test_post_is_not_repeated_after_a_read_timeout(tmp_path: Path) -> None:
    route = respx.post(SUBMIT).mock(side_effect=httpx.ReadTimeout("slow"))
    with AgentClient(cfg(), KEY, sleep=lambda _s: None) as client, pytest.raises(AgentError) as e:
        client.submit(parsed(tmp_path))
    assert route.call_count == 1
    assert "did not answer in time" in str(e.value)


@respx.mock
def test_unreachable_server_is_reported() -> None:
    respx.get(WHOAMI).mock(side_effect=httpx.ConnectError("no route"))
    with AgentClient(cfg(), KEY, sleep=lambda _s: None) as client, pytest.raises(AgentError) as e:
        client.whoami()
    assert "cannot reach the server: no route" in str(e.value)


@respx.mock
def test_redirects_are_not_followed() -> None:
    respx.get(WHOAMI).mock(
        return_value=httpx.Response(302, headers={"Location": "https://elsewhere.test/"})
    )
    with AgentClient(cfg(), KEY) as client, pytest.raises(AgentError, match="redirect"):
        client.whoami()


@respx.mock
def test_unexpected_answer_is_reported() -> None:
    respx.get(WHOAMI).mock(return_value=httpx.Response(200, text="<html>proxy</html>"))
    with AgentClient(cfg(), KEY) as client, pytest.raises(AgentError, match="not understood"):
        client.whoami()


@respx.mock
def test_problem_detail_is_shown_for_422(tmp_path: Path) -> None:
    respx.post(SUBMIT).mock(
        return_value=httpx.Response(422, json={"detail": "schema_version must be 1.0"})
    )
    with AgentClient(cfg(), KEY) as client, pytest.raises(AgentError) as e:
        client.submit(parsed(tmp_path))
    assert str(e.value) == "the server rejected the parsed stack: schema_version must be 1.0"


@respx.mock
def test_non_problem_error_bodies_are_ignored() -> None:
    respx.get(WHOAMI).mock(
        side_effect=[httpx.Response(500, text="oops"), httpx.Response(418, json=[1])]
    )
    with AgentClient(cfg(), KEY) as client:
        with pytest.raises(AgentError, match=r"^the server answered 500$"):
            client.whoami()
        with pytest.raises(AgentError, match=r"^the server answered 418$"):
            client.whoami()


# --- commands -------------------------------------------------------------------------------


@respx.mock
def test_dry_run_writes_payload_and_sends_nothing(tmp_path: Path) -> None:
    out = tmp_path / "stack.json"
    r = run("scan", str(FIX / "aws_dating_app"), "--dry-run", "--out", str(out))
    assert r.exit_code == 0, r.output
    assert "nothing was sent" in r.output
    assert ParsedStack.model_validate_json(out.read_text()).stack_kind == "terraform"
    assert not respx.calls


@respx.mock
def test_payload_contains_no_file_contents(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    route = respx.post(SUBMIT).mock(return_value=accepted())
    r = run("scan", str(stack_dir(tmp_path)), "--url", URL, "--project", PROJECT)
    assert r.exit_code == 0, r.output
    payload = gzip.decompress(route.calls.last.request.content).decode()
    assert "aws_sqs_queue.q" in payload
    assert MARKER not in payload
    assert "must never leave" not in payload


@respx.mock
def test_scan_prints_the_web_page_not_the_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    assert run("login", "--url", URL, "--project", PROJECT).exit_code == 0
    respx.post(SUBMIT).mock(return_value=accepted())
    out = tmp_path / "sent.json"
    r = run("scan", str(stack_dir(tmp_path)), "--var", "env=prod", "--out", str(out))
    assert r.exit_code == 0, r.output
    assert f"scan {SCAN} queued: {WEB}" in r.stdout
    assert "/api/v1/" not in r.stdout
    assert out.is_file()
    assert KEY not in r.output


def test_scan_without_config_or_key_fails_cleanly(tmp_path: Path) -> None:
    r = run("scan", str(stack_dir(tmp_path)))
    assert r.exit_code == 2
    assert "no server URL" in r.output
    r = run("scan", str(stack_dir(tmp_path / "b")), "--url", URL, "--project", PROJECT)
    assert r.exit_code == 2
    assert "no agent key" in r.output


def test_scan_refuses_plain_http(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    r = run(
        "scan", str(stack_dir(tmp_path)), "--url", "http://sw.example.test", "--project", PROJECT
    )
    assert r.exit_code == 2
    assert "must use https" in r.output


@respx.mock
def test_scan_reports_server_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    respx.post(SUBMIT).mock(return_value=httpx.Response(404, json={"detail": "Not found"}))
    r = run("scan", str(stack_dir(tmp_path)), "--url", URL, "--project", PROJECT)
    assert r.exit_code == 3
    assert "project was not found" in r.output


def test_scan_reports_unreadable_stack(tmp_path: Path) -> None:
    bad = tmp_path / "notazip.txt"
    bad.write_text("hello")
    r = run("scan", str(bad), "--dry-run")
    assert r.exit_code == 1
    assert "not a directory or a zip archive" in r.output
    r = run("scan", str(stack_dir(tmp_path)), "--dry-run", "--out", str(tmp_path / "no" / "x"))
    assert r.exit_code == 1
    assert "cannot write" in r.output


@respx.mock
def test_status_shows_key_project(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    assert run("login", "--url", URL, "--project", PROJECT).exit_code == 0
    respx.get(WHOAMI).mock(return_value=httpx.Response(200, json=whoami_body()))
    r = run("status")
    assert r.exit_code == 0, r.output
    assert "key from: environment variable STACKWEIGHT_AGENT_KEY" in r.stdout
    assert f"key: ci for project dating app ({PROJECT})" in r.stdout
    assert "warning" not in r.output
    assert KEY not in r.output


@respx.mock
def test_status_warns_on_expiry_and_other_project(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    body = whoami_body(datetime.now(UTC) + timedelta(days=3))
    body["project_id"] = "0193f5a2-7c4e-7a10-8000-000000000002"
    body["expires_at"] = body["expires_at"].replace("+00:00", "")
    respx.get(WHOAMI).mock(return_value=httpx.Response(200, json=body))
    r = run("whoami", "--url", URL, "--project", PROJECT)
    assert r.exit_code == 0, r.output
    assert "expires soon" in r.output
    assert "not the configured" in r.output


@respx.mock
def test_status_reports_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    r = run("status")
    assert r.exit_code == 2
    assert "(not found)" in r.output
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    respx.get(WHOAMI).mock(return_value=httpx.Response(401))
    r = run("status", "--url", URL, "--project", PROJECT)
    assert r.exit_code == 3
    assert "refused" in r.output


# --- following a scan -----------------------------------------------------------------------

EVENTS = f"{URL}/api/v1/scans/{SCAN}/events"


def sse(*events: dict[str, object]) -> httpx.Response:
    body = "".join(f"event: {e['stage']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx.Response(
        200, text=": comment\n\n" + body, headers={"content-type": "text/event-stream"}
    )


def test_sse_data_joins_lines_and_skips_comments() -> None:
    lines = [": hello", "event: x", "data: a", "data:b", "", "", "data: tail"]
    assert list(agent_client.sse_data(lines)) == ["a\nb", "tail"]


@respx.mock
def test_scan_wait_follows_progress_until_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    respx.post(SUBMIT).mock(return_value=accepted())
    respx.get(EVENTS).mock(
        return_value=sse(
            {"stage": "evaluating", "message": "Load sweep: point 3 of 20", "progress": 0.2},
            {"stage": "evaluating", "message": "Load sweep: point 9 of 20", "progress": 0.5},
            {"stage": "pricing_unknown_field", "message": 1},
            {"stage": "done", "message": "The estimate is ready.", "progress": 1.0},
        )
    )
    r = run("scan", str(stack_dir(tmp_path)), "--url", URL, "--project", PROJECT, "--wait")
    assert r.exit_code == 0, r.output
    assert f"scan {SCAN} done: The estimate is ready." in r.stdout
    # Not a terminal: one plain line per stage on standard error, no cursor control.
    assert r.stderr.count("Load sweep") == 1
    assert "\x1b" not in r.output


@respx.mock
def test_scan_wait_quiet_shows_only_the_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    respx.post(SUBMIT).mock(return_value=accepted())
    respx.get(EVENTS).mock(
        return_value=sse(
            {"stage": "parsing", "message": "Parsing"},
            {"stage": "done", "message": "The estimate is ready."},
        )
    )
    r = run("scan", str(stack_dir(tmp_path)), "--url", URL, "--project", PROJECT, "--wait", "-q")
    assert r.exit_code == 0, r.output
    assert r.stderr == ""


@respx.mock
def test_scan_wait_reports_a_failed_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    respx.post(SUBMIT).mock(return_value=accepted())
    respx.get(EVENTS).mock(
        return_value=sse({"stage": "failed", "message": "The estimate could not be computed."})
    )
    r = run("scan", str(stack_dir(tmp_path)), "--url", URL, "--project", PROJECT, "--wait")
    assert r.exit_code == 4
    assert "failed: The estimate could not be computed." in r.output


@respx.mock
def test_scan_wait_without_results_scope_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    respx.post(SUBMIT).mock(return_value=accepted())
    respx.get(EVENTS).mock(return_value=httpx.Response(403, json={"detail": "no"}))
    r = run("scan", str(stack_dir(tmp_path)), "--url", URL, "--project", PROJECT, "--wait")
    assert r.exit_code == 0, r.output
    assert "results.read" in r.stderr
    assert f"scan {SCAN} queued" in r.stdout


@respx.mock
def test_follow_reopens_a_dropped_stream() -> None:
    respx.get(EVENTS).mock(
        side_effect=[
            httpx.ReadTimeout("slow"),
            sse({"stage": "parsing", "message": "Parsing"}),
            sse({"stage": "done", "message": "ready"}),
        ]
    )
    with AgentClient(cfg(), KEY) as client:
        stages = [e.stage for e in client.follow(SCAN)]
    assert stages == ["parsing", "done"]


def test_follow_refuses_a_bad_scan_id() -> None:
    with AgentClient(cfg(), KEY) as client, pytest.raises(AgentError, match="not valid"):
        list(client.follow("../admin"))


@respx.mock
def test_follow_gives_up_after_repeated_drops() -> None:
    respx.get(EVENTS).mock(side_effect=httpx.ReadTimeout("slow"))
    with AgentClient(cfg(), KEY) as client, pytest.raises(AgentError, match="in time"):
        list(client.follow(SCAN))


def test_event_text_has_percentage_and_time_left() -> None:
    from stackweight.cli.agent_client import ScanProgress
    from stackweight.cli.agent_cmd import event_text

    event = ScanProgress(
        stage="evaluating", message="Load sweep: point 7 of 20", progress=0.35, eta_seconds=12
    )
    assert event_text(event) == "Load sweep: point 7 of 20, 35%, about 10 s left"
    assert event_text(ScanProgress(stage="done", message="ready", progress=1.0)) == "ready"


@respx.mock
@pytest.mark.parametrize("web_url", [None, "javascript:alert(1)", f"{URL}/x\x1b[2J"])
def test_scan_without_a_usable_web_page_points_to_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, web_url: str | None
) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    respx.post(SUBMIT).mock(return_value=accepted(web_url))
    r = run("scan", str(stack_dir(tmp_path)), "--url", URL, "--project", PROJECT)
    assert r.exit_code == 0, r.output
    assert f"scan {SCAN} queued: open it from the project's Scans page" in r.stdout
    assert "\x1b" not in r.stdout


LIST = f"{URL}/api/v1/projects/{PROJECT}/scans"
ONE = f"{URL}/api/v1/scans/{SCAN}"


def scan_row(**kw: object) -> dict[str, object]:
    return {
        "id": SCAN,
        "number": 4,
        "name": None,
        "display_name": "Scan #4",
        "status": "done",
        "source": "agent",
        "stack_kind": "terraform",
        "stats": {"resources": 12},
        "created_at": "2026-12-23T09:00:00Z",
        "parent_scan_id": None,
        "future_field": 1,
        **kw,
    }


@respx.mock
def test_scans_list_prints_rows_and_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    respx.get(LIST).mock(return_value=httpx.Response(200, json=[scan_row()]))
    r = run("scans", "list", "--url", URL, "--project", PROJECT)
    assert r.exit_code == 0, r.output
    assert "#4  Scan #4  done  agent  12 resources  2026-12-23 09:00 UTC" in r.stdout
    j = run("scans", "list", "--url", URL, "--project", PROJECT, "--json")
    assert json.loads(j.stdout)[0]["number"] == 4


@respx.mock
def test_scans_list_without_results_scope_names_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    respx.get(LIST).mock(
        return_value=httpx.Response(403, json={"detail": "no", "code": "agent_key_scope_missing"})
    )
    r = run("scans", "list", "--url", URL, "--project", PROJECT)
    assert r.exit_code == 3
    assert "results.read" in r.stderr and "scans.manage" in r.stderr


@respx.mock
def test_scans_rename_by_number_and_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    respx.get(LIST).mock(return_value=httpx.Response(200, json=[scan_row()]))
    route = respx.patch(ONE).mock(
        return_value=httpx.Response(200, json=scan_row(name="nightly", display_name="nightly"))
    )
    r = run("scans", "rename", "#4", "  nightly ", "--url", URL, "--project", PROJECT)
    assert r.exit_code == 0, r.output
    assert json.loads(route.calls.last.request.content) == {"name": "nightly"}
    assert f"renamed scan {SCAN}: nightly" in r.stdout
    r = run("scans", "rename", SCAN, "--reset", "--url", URL, "--project", PROJECT)
    assert r.exit_code == 0, r.output
    assert json.loads(route.calls.last.request.content) == {"name": None}
    assert run("scans", "rename", SCAN, "--url", URL, "--project", PROJECT).exit_code == 2


@respx.mock
def test_scans_rename_unknown_number_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    respx.get(LIST).mock(return_value=httpx.Response(200, json=[scan_row()]))
    r = run("scans", "rename", "9", "x", "--url", URL, "--project", PROJECT)
    assert r.exit_code == 3
    assert "no scan #9" in r.stderr


def test_scans_rename_refuses_a_bad_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    r = run("scans", "rename", "../x", "y", "--url", URL, "--project", PROJECT)
    assert r.exit_code == 3
    assert "not a scan id" in r.stderr


@respx.mock
def test_scans_delete_needs_yes_outside_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    route = respx.delete(ONE).mock(return_value=httpx.Response(204))
    r = run("scans", "delete", SCAN, "--url", URL, "--project", PROJECT)
    assert r.exit_code == 2 and "--yes" in r.stderr
    assert not route.called
    r = run("scans", "delete", SCAN, "--yes", "--url", URL, "--project", PROJECT)
    assert r.exit_code == 0, r.output
    assert route.called and f"deleted scan {SCAN}" in r.stdout


@respx.mock
def test_scans_delete_asks_on_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    monkeypatch.setattr("stackweight.cli.agent_cmd._interactive", lambda: True)
    respx.get(LIST).mock(return_value=httpx.Response(200, json=[scan_row()]))
    route = respx.delete(ONE).mock(return_value=httpx.Response(204))
    r = run("scans", "delete", "4", "--url", URL, "--project", PROJECT, input="n\n")
    assert r.exit_code == 0 and "nothing was deleted" in r.stdout
    assert not route.called
    r = run("scans", "delete", "4", "--url", URL, "--project", PROJECT, input="y\n")
    assert r.exit_code == 0, r.output
    assert "Delete Scan #4" in r.stdout and route.called


@respx.mock
def test_scans_delete_without_scope_explains(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", KEY)
    respx.delete(ONE).mock(
        return_value=httpx.Response(
            403, json={"detail": "This agent key's scopes do not allow this action."}
        )
    )
    r = run("scans", "delete", SCAN, "-y", "--url", URL, "--project", PROJECT)
    assert r.exit_code == 3
    assert "scans.manage" in r.stderr
