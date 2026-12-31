"""A stand-in for cloudg, and a server that has one scan to give."""

from __future__ import annotations

import json
import os
import sys
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from stackweight.cli.agent_config import AgentConfig
from stackweight.cli.scanner_cmd import Scanner, ScannerClient
from stackweight.security import LiveCloud
from support.running import SHOP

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
