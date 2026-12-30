"""``stackweight agent scanner``: taking work, reading, stopping, and a server that goes away."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from support.running import SHOP
from typer.testing import CliRunner

from stackweight.cli import scanner_cmd
from stackweight.cli.agent_config import AgentConfig, AgentConfigError
from stackweight.cli.app import app
from stackweight.cli.scanner_cmd import Scanner, ScannerClient
from stackweight.security import LiveCloud, read_cloudg
from stackweight.security.reader import accounts, read_cloud
from stackweight.security.running import CloudgRun, Scope

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in is a script")

KEY = "swk_abc_" + "k" * 40
JOB = {
    "id": str(uuid.uuid4()),
    "clouds": ["aws"],
    "regions": ["eu-west-1"],
    "clusters": False,
    "depth": "map",
}
COPY = f"""
out = sys.argv[sys.argv.index("-o") + 1]
open(os.environ["NOTES"], "a").write(" ".join(sys.argv[1:]) + chr(10))
if "map" in sys.argv:
    shutil.copytree({str(SHOP / "changed")!r}, out)
"""


@pytest.fixture
def cloudg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], Path]:
    """Return what puts a stand-in for cloudg on the path; its arguments go to a file."""
    notes = tmp_path / "notes"
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("NOTES", str(notes))
    monkeypatch.setenv("STACKWEIGHT_SCANNER_KEYS", KEY)

    def put(body: str) -> Path:
        program = folder / "cloudg"
        text = f"#!{sys.executable}\nimport json, os, shutil, sys, time\n{body}"
        program.write_text(text, encoding="utf-8")
        program.chmod(0o755)
        return notes

    return put


class Server:
    """A server with one scan to give, and what it was told."""

    def __init__(self, job: dict[str, Any] | None = None, *, go_on: bool = True) -> None:
        self.job: dict[str, Any] | None = {**JOB, **(job or {})}
        self.go_on = go_on
        self.away = 0
        self.told: list[tuple[str, Any]] = []

    def answer(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        what = request.url.path.rsplit("/", 1)[1]
        if what == "result":
            if self.away:
                self.away -= 1
                return httpx.Response(500, json={"detail": "starting"})
            self.told.append((what, LiveCloud.unpacked(request.content)))
            return httpx.Response(204)
        body = json.loads(request.content or b"null")
        self.told.append((what, body))
        if what == "claim":
            job, self.job = self.job, None
            return httpx.Response(200, json=job) if job else httpx.Response(204)
        if what == "progress":
            return httpx.Response(200, json={"go_on": self.go_on})
        return httpx.Response(204)

    def scanner(self, clouds: tuple[str, ...] = ("aws",), **kwargs: Any) -> Scanner:
        config = AgentConfig.model_validate(
            {"url": "http://server:8000", "project_id": str(uuid.uuid4()), "inside": True}
        )
        client = ScannerClient(
            config, KEY, transport=httpx.MockTransport(self.answer), sleep=lambda _: None
        )
        self.words: list[str] = []
        self.waits: list[float] = []
        return Scanner([client], clouds, say=self.words.append, sleep=self.waits.append, **kwargs)

    def last(self) -> tuple[str, Any]:
        return self.told[-1]


def test_it_takes_a_scan_and_sends_what_it_read(
    cloudg: Callable[[str], Path], tmp_path: Path
) -> None:
    notes = cloudg(COPY)
    server = Server()
    scanner = server.scanner(alive=tmp_path / "alive")
    assert scanner.turn()
    assert [what for what, _ in server.told] == ["claim", "progress", "result"]
    assert server.told[0][1] == {"accounts": ["aws:unknown"], "new": True}
    assert server.told[1][1] == {"step": "Reading the account"}
    assert server.last()[1] == read_cloudg(SHOP / "changed")
    assert "map -p aws --regions eu-west-1 --attack-paths" in notes.read_text(encoding="utf-8")
    assert (tmp_path / "alive").exists()
    assert not scanner.turn()  # nothing more to do, and it is not new any more
    assert server.last() == ("claim", {"accounts": ["aws:unknown"], "new": False})


def test_it_says_which_environment_it_reads(cloudg: Callable[[str], Path]) -> None:
    cloudg(COPY)
    server = Server()
    server.scanner(environment="prod").turn()
    assert server.told[0] == (
        "claim",
        {"accounts": ["aws:unknown"], "new": True, "environment": "prod"},
    )


def test_a_result_waits_for_a_server_that_starts_again(cloudg: Callable[[str], Path]) -> None:
    cloudg(COPY)
    server = Server()
    server.away = 6
    server.scanner().turn()
    assert server.last()[0] == "result"
    assert len(server.waits) == 6


def test_a_cancelled_scan_ends_cloudg_and_what_it_started(
    cloudg: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scanner_cmd, "SAY_EVERY", 0.0)
    body = 'import subprocess\nchild = subprocess.Popen(["sleep", "60"])\n'
    notes = cloudg(body + 'open(os.environ["NOTES"], "w").write(str(child.pid))\ntime.sleep(60)')
    server = Server()
    seen = []

    def go_on(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("progress"):
            seen.append(notes.exists() and notes.read_text(encoding="utf-8"))
            return httpx.Response(200, json={"go_on": not seen[-1]})
        return Server.answer(server, request)

    monkeypatch.setattr(server, "answer", go_on)
    started = time.monotonic()
    server.scanner().turn()
    assert time.monotonic() - started < 20
    assert server.words[-1] == "stopped, because it was cancelled on the server"
    assert [what for what, _ in server.told] == ["claim"]
    child = int(seen[-1])
    state = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(child)], capture_output=True, text=True, check=False
    )
    assert state.stdout.strip() in ("", "Z", "Zs")


def test_a_failure_is_told_with_its_reason_and_no_secret(cloudg: Callable[[str], Path]) -> None:
    said = {"level": "ERROR", "message": "login failed: password=hunter2hunter2"}
    cloudg(f"print({json.dumps(json.dumps(said))}, file=sys.stderr)\nsys.exit(3)")
    server = Server()
    server.scanner().turn()
    what, body = server.last()
    assert what == "failed"
    assert body["error"].startswith("cloudg ended with status 3: login failed")
    assert "hunter2" not in body["error"]


def test_no_sign_in_is_a_failure_and_no_empty_map(cloudg: Callable[[str], Path]) -> None:
    coverage = [{"services": [{"service": "ec2", "status": "FAILED", "error": "no credentials"}]}]
    held = json.dumps({"assets": [], "coverage": coverage})
    cloudg(
        'out = sys.argv[sys.argv.index("-o") + 1]\nos.makedirs(out)\n'
        f'open(out + "/inventory-map.json", "w").write({held!r})\n'
    )
    server = Server()
    server.scanner().turn()
    assert server.last() == (
        "failed",
        {
            "error": "cloudg could read nothing of the account. The first reason: no credentials",
        },
    )


def test_a_cloud_without_a_sign_in_is_said(cloudg: Callable[[str], Path]) -> None:
    cloudg(COPY)
    server = Server({"clouds": ["aws", "azure"]})
    server.scanner().turn()
    assert server.last()[1].missed == ["The scanner is not signed in to Azure."]
    server = Server({"clouds": ["gcp"]})
    server.scanner().turn()
    assert (
        "The code runs on Google Cloud, and the scanner is signed in to AWS"
        in (server.last()[1]["error"])
    )


def test_a_full_scan_runs_the_others_after_the_map(cloudg: Callable[[str], Path]) -> None:
    notes = cloudg(COPY)
    server = Server({"depth": "full"})
    server.scanner().turn()
    first, second = notes.read_text(encoding="utf-8").splitlines()
    assert " map " in first
    assert " run -p aws --regions eu-west-1 --terraform" in second
    assert "--scanners prowler,checkov,trivy,iam" in second
    assert server.last()[1].missed == []


def test_a_scanner_that_did_not_look_is_said(cloudg: Callable[[str], Path]) -> None:
    log = {"level": "WARNING", "logger": "cloudg.scanners.prowler"}
    exited = [
        json.dumps({**log, "message": f"[Prowler] Exited with code {code} after 0s"})
        for code in (1, 3)
    ]
    cloudg(
        COPY + "else:\n"
        "    print('  \\u2298 Trivy: not installed (https://trivy.dev/)')\n"
        "    print('  \\u2298 ScoutSuite: not enabled')\n"
        "    print('  \\u2713 Checkov: 3 findings')\n"
        f"    print(*{exited!r}, sep=chr(10), file=sys.stderr)\n"
    )
    server = Server({"depth": "full"})
    server.scanner().turn()
    assert sorted(server.last()[1].missed) == [
        "Not every scanner looked. Trivy: not installed (https://trivy.dev/)",
        "Not every scanner looked. [Prowler] Exited with code 1 after 0s",
    ]


def test_a_full_scan_that_fails_keeps_the_map(cloudg: Callable[[str], Path]) -> None:
    cloudg(COPY + "else:\n    sys.exit(1)\n")
    server = Server({"depth": "full"})
    server.scanner().turn()
    what, live = server.last()
    assert what == "result"
    assert live.resources
    assert "only cloudg's own part is here" in live.missed[0]


def test_cloudg_gets_the_sign_in_and_no_key(cloudg: Callable[[str], Path]) -> None:
    notes = cloudg(
        'open(os.environ["NOTES"], "w").write(json.dumps(dict(os.environ)))\nsys.exit(1)'
    )
    with pytest.raises(CloudgRun):
        read_cloud(Scope(("aws",)), lambda _: True)
    assert KEY not in notes.read_text(encoding="utf-8")


def test_who_it_is_signed_in_as(
    cloudg: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AZURE_SUBSCRIPTION_ID", "sub-1")
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.delenv("GCP_PROJECT_ID", raising=False)
    cloudg("")
    # The Python of these tests has no boto3, as a machine without a sign-in has no answer.
    assert accounts(["aws", "azure", "gcp"]) == ["aws:unknown", "azure:sub-1", "gcp:unknown"]


def test_a_server_that_is_away_is_said_once(cloudg: Callable[[str], Path]) -> None:
    cloudg(COPY)
    server = Server()
    server.answer = lambda _: httpx.Response(503)  # type: ignore[method-assign]
    scanner = server.scanner()
    assert not scanner.turn()
    assert not scanner.turn()
    assert len(server.words) == 1
    assert server.words[0].startswith("can't ask for work")


def test_plain_http_only_to_the_container_next_door() -> None:
    who = {"project_id": str(uuid.uuid4()), "inside": True}
    ScannerClient(AgentConfig.model_validate({"url": "http://server:8000", **who}), KEY)
    for url in ("http://sw.example.com", "http://10.0.0.7:8000", "http://[2001:db8::1]"):
        with pytest.raises(AgentConfigError):
            ScannerClient(AgentConfig.model_validate({"url": url, **who}), KEY)
    outside = AgentConfig.model_validate(
        {"url": "http://server:8000", "project_id": who["project_id"]}
    )
    with pytest.raises(AgentConfigError):
        ScannerClient(outside, KEY)


def run(*args: str, code: int = 2, env: dict[str, str] | None = None) -> str:
    result = CliRunner().invoke(app, ["agent", "scanner", *args], env=env)
    assert result.exit_code == code, result.output
    return result.output


def test_what_is_missing_is_said(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("STACKWEIGHT_AGENT_URL", "STACKWEIGHT_SCANNER_KEYS"):
        monkeypatch.delenv(name, raising=False)
    url = ("--url", "https://sw.example.com")
    assert "no server URL" in run()
    assert "no key: set STACKWEIGHT_SCANNER_KEYS" in run(*url)
    assert "takes aws, azure and gcp" in run(*url, "--clouds", "ibm")
    assert "is not valid" in run("--url", "nothing")
    monkeypatch.setenv("STACKWEIGHT_SCANNER_KEYS_FILE", str(tmp_path / "keys"))
    assert f"or write it to {tmp_path / 'keys'}. A project's" in run(*url)
    (tmp_path / "keys").mkdir()
    assert "can't be read" in run(*url)
    (tmp_path / "keys").rmdir()
    (tmp_path / "keys").write_text("wrong\n", encoding="utf-8")
    assert "not in the expected format" in run(*url)


def test_it_ends_when_it_is_asked_to(tmp_path: Path) -> None:
    env = {
        **os.environ,
        "STACKWEIGHT_SCANNER_KEYS": KEY,
        "STACKWEIGHT_AGENT_URL": "http://localhost:9",
    }
    alive = tmp_path / "alive"
    line = [sys.executable, "-m", "stackweight", "agent", "scanner", "--alive", str(alive)]
    process = subprocess.Popen(line, env=env, stderr=subprocess.PIPE, text=True)
    for _ in range(200):
        if alive.exists():
            break
        time.sleep(0.1)
    process.send_signal(signal.SIGTERM)
    _, said = process.communicate(timeout=20)
    assert process.returncode == 0
    assert said.rstrip().endswith("stopped")


def counting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    """Put a stand-in for GVA's Python in place."""
    program = tmp_path / "gva-python"
    program.write_text(f"#!{sys.executable}\nimport json, sys, time\n{body}\n", encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("STACKWEIGHT_GVA_PYTHON", str(program))


EMPTY = {
    "first": 1798437600,
    "last": 1798437900,
    "kinds": ["vpc_flow"],
    "records": 2,
    "cut": False,
    "watched": {},
    "visits": [],
    "changes": [],
}


@pytest.mark.parametrize(("body", "read"), [(f"print(json.dumps({EMPTY}))", True), ("1/0", False)])
def test_logs_come_with_the_map_or_the_map_says_why_not(
    body: str,
    read: bool,
    cloudg: Callable[[str], Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cloudg(COPY)
    counting(tmp_path, monkeypatch, body)
    server = Server()
    assert server.scanner(logs=("s3://logs/x", 7)).turn()
    what, live = server.last()
    assert what == "result"
    assert (live.logs is not None) is read
    assert any("The logs were not read" in m for m in live.missed) is not read


def test_a_cancel_also_stops_the_reading_of_logs(
    cloudg: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloudg(COPY)
    counting(tmp_path, monkeypatch, "time.sleep(30)")
    monkeypatch.setattr(scanner_cmd, "SAY_EVERY", 0.0)
    server = Server()
    answer = server.answer

    def cancelled(request: httpx.Request) -> httpx.Response:
        server.go_on = b"logs" not in (request.content or b"")
        return answer(request)

    monkeypatch.setattr(server, "answer", cancelled)
    started = time.monotonic()
    assert server.scanner(logs=("s3://logs/x", 7)).turn()
    assert time.monotonic() - started < 10
    assert server.last() == ("progress", {"step": "Reading the logs"})
