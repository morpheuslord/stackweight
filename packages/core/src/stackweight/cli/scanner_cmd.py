"""``stackweight agent scanner``: read the cloud whenever a Stackweight server asks for it.

It runs next to a server, or anywhere that reaches one, for as long as it is left to. It alone is
signed in to the cloud: the server only says which clouds and regions to read, and gets what the
security map needs, without secrets. It holds one key per project, with the scope
``security.scan`` and nothing else.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import time
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Annotated, Final, Literal

import typer
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from stackweight.cli.agent_client import AgentClient, AgentError
from stackweight.cli.agent_config import (
    ENV_CA_BUNDLE,
    ENV_URL,
    AgentConfig,
    AgentConfigError,
    check_key_format,
)
from stackweight.errors import StackweightError
from stackweight.security.logs import LogsError, count_logs, with_logs
from stackweight.security.model import LiveCloud
from stackweight.security.reader import Stopped, accounts, read_cloud
from stackweight.security.running import CloudgRun, Scope

__all__ = ["Scanner", "ScannerClient", "scanner_cmd"]

ENV_KEYS: Final = "STACKWEIGHT_SCANNER_KEYS"
ENV_KEYS_FILE: Final = "STACKWEIGHT_SCANNER_KEYS_FILE"
ENV_CLOUDS: Final = "STACKWEIGHT_SCANNER_CLOUDS"
ENV_ENVIRONMENT: Final = "STACKWEIGHT_SCANNER_ENVIRONMENT"
ENV_LOGS: Final = "STACKWEIGHT_SCANNER_LOGS"
ENV_LOGS_DAYS: Final = "STACKWEIGHT_SCANNER_LOGS_DAYS"

ASK_EVERY: Final = 10.0
"""Seconds between two questions for work."""
SAY_EVERY: Final = 20.0
"""Seconds between two words about how a scan goes. The server waits for 5 minutes."""
WHO_EVERY: Final = 600.0
SEND_TRIES: Final = 12
"""How often a result is sent when the server is not there: for about ten minutes."""
_NOBODY: Final = str(uuid.UUID(int=0))


def _named(clouds: Sequence[str]) -> str:
    names = {"aws": "AWS", "azure": "Azure", "gcp": "Google Cloud"}
    return " and ".join(names[c] for c in clouds)


class Job(BaseModel):
    """A scan to do, as the server hands it out."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    id: uuid.UUID
    clouds: list[Literal["aws", "azure", "gcp"]]
    regions: list[Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{1,40}$")]] = []
    clusters: bool = False
    depth: str = "map"

    def scope(self, clouds: Sequence[str]) -> Scope:
        """Return what cloudg reads for it, in the clouds that the scanner is signed in to.

        Raises:
            CloudgRun: That is none of those the code uses.
        """
        found = tuple(c for c in self.clouds if c in clouds)
        if not found:
            msg = (
                f"The code runs on {_named(self.clouds)}, and the scanner is signed in to "
                f"{_named(clouds)}. Set {ENV_CLOUDS} and give it a sign-in there."
            )
            raise CloudgRun(msg)
        return Scope(found, tuple(self.regions), self.clusters)


class ScannerClient(AgentClient):
    """What a scanner asks and tells the server, with the key of one project."""

    def claim(self, held: Sequence[str], *, new: bool, environment: str = "") -> Job | None:
        """Take the next scan of an environment, or ``None`` when there is nothing to do."""
        body: dict[str, object] = {"accounts": list(held), "new": new}
        if environment:
            body["environment"] = environment
        response = self._tell("claim", body)
        if response == b"":
            return None
        try:
            return Job.model_validate_json(response)
        except ValidationError:
            msg = "the server's answer was not understood; it may be another version"
            raise AgentError(msg) from None

    def progress(self, job: Job, step: str) -> bool:
        """Say what happens now, and return whether to go on."""
        said = json.loads(self._tell(f"scans/{job.id}/progress", {"step": step}))
        return bool(said.get("go_on", True))

    def result(self, job: Job, live: LiveCloud) -> None:
        """Send what was read. Sending it again does no harm."""
        self._request(
            "PUT",
            f"/api/v1/scanner/scans/{job.id}/result",
            content=live.packed(),
            headers={"Content-Type": "application/gzip"},
        )

    def failed(self, job: Job, error: str) -> None:
        """Say why there is nothing to send."""
        self._tell(f"scans/{job.id}/failed", {"error": error[:3900] or "It failed."})

    def _tell(self, path: str, body: dict[str, object]) -> bytes:
        response = self._request(
            "POST",
            f"/api/v1/scanner/{path}",
            content=json.dumps(body).encode("utf-8", "replace"),
            headers={"Content-Type": "application/json"},
        )
        return bytes(response.content)


class Scanner:
    """Asks each project's server for work in turn, and does one scan at a time."""

    def __init__(
        self,
        clients: Sequence[ScannerClient],
        clouds: Sequence[str],
        *,
        say: Callable[[str], None],
        sleep: Callable[[float], None] = time.sleep,
        alive: Path | None = None,
        logs: tuple[str, int] | None = None,
        environment: str = "",
    ) -> None:
        """Prepare it.

        ``alive`` is a file that is touched as long as everything goes on. ``logs`` says where the
        logs of the account are and how many days of them count; the server has no say in it.
        ``environment`` is the one that it is signed in to; it is given scans of no other.
        """
        self._clients = clients
        self._clouds = clouds
        self._say = say
        self._sleep = sleep
        self._alive = alive
        self._logs = logs
        self._environment = environment
        self._new = {id(c) for c in clients}
        self._held: list[str] = []
        self._asked_who = -WHO_EVERY
        self._last_word = ""

    def run(self) -> None:
        """Work until somebody interrupts it."""
        while True:
            if not self.turn():
                self._sleep(ASK_EVERY)

    def turn(self) -> bool:
        """Ask every project once, and do what there is. Returns whether there was anything."""
        self._touch()
        worked = False
        for client in self._clients:
            try:
                new = id(client) in self._new
                job = client.claim(self._accounts(), new=new, environment=self._environment)
            except AgentError as exc:
                self._once(f"can't ask for work: {exc}")
                continue
            self._new.discard(id(client))
            if job is None:
                self._once("waiting for work")
                continue
            worked = True
            self._do(client, job)
            self._asked_who = -WHO_EVERY  # the sign-in may be another one by now
        return worked

    # -- one scan ----------------------------------------------------------------------------------

    def _do(self, client: ScannerClient, job: Job) -> None:
        where = f"{', '.join(job.clouds)} in {', '.join(job.regions) or 'the usual regions'}"
        self._once(f"reading {where}")
        started = time.monotonic()
        try:
            scope = job.scope(self._clouds)
            watch = self._watcher(client, job)
            live = read_cloud(scope, watch, full=job.depth == "full")
            if self._logs is not None and "aws" in scope.providers:
                live = self._with_logs(live, watch)
        except Stopped:
            self._once("stopped, because it was cancelled on the server")
            return
        except (StackweightError, OSError) as exc:  # an OSError is a full disk, for example
            why = str(exc)
            self._once(f"failed: {why}")
            self._send(lambda: client.failed(job, why))
            return
        if len(scope.providers) < len(job.clouds):
            left = _named([c for c in job.clouds if c not in scope.providers])
            missed = [*live.missed, f"The scanner is not signed in to {left}."]
            live = live.model_copy(update={"missed": missed})
        if self._send(lambda: client.result(job, live)):
            took = round(time.monotonic() - started)
            self._once(f"done in {took} s, {len(live.resources)} resources read")

    def _with_logs(self, live: LiveCloud, watch: Callable[[str], bool]) -> LiveCloud:
        """Add what the logs say. Without them the map is there all the same, and says so."""
        if self._logs is None:
            return live
        where, days = self._logs
        wanted = True

        def go_on() -> bool:
            nonlocal wanted
            wanted = watch("Reading the logs")
            return wanted

        try:
            return with_logs(live, count_logs(where, days, {}, go_on))
        except LogsError as exc:
            if not wanted:
                raise Stopped from None
            missed = f"The logs were not read: {exc}"
            self._once(missed)
            return live.model_copy(update={"missed": [*live.missed, missed[:500]]})

    def _watcher(self, client: ScannerClient, job: Job) -> Callable[[str], bool]:
        """Return what is asked twice a second whether to go on."""
        last = -SAY_EVERY

        def watch(step: str) -> bool:
            nonlocal last
            if time.monotonic() - last < SAY_EVERY:
                return True
            last = time.monotonic()
            self._touch()
            for other in self._clients:
                if other is not client:  # so that their projects see that somebody is there
                    self._quietly(other)
            try:
                return client.progress(job, step)
            except AgentError as exc:
                # A server that starts again is back soon. One that has no such scan is not.
                return exc.status is None or exc.status == 429 or exc.status >= 500

        return watch

    @staticmethod
    def _quietly(client: ScannerClient) -> None:
        with contextlib.suppress(AgentError):  # it is asked for work later, and says so then
            client.whoami()

    def _send(self, send: Callable[[], None]) -> bool:
        """Send something that must arrive, for as long as the server may be away."""
        for attempt in range(SEND_TRIES):
            try:
                send()
            except AgentError as exc:
                gone = exc.status is None or exc.status == 429 or exc.status >= 500
                self._once(f"can't send it: {exc}")
                if not gone or attempt == SEND_TRIES - 1:
                    return False
                self._sleep(min(60.0, 2.0**attempt))
                self._touch()
            else:
                return True
        return False  # pragma: no cover - the last try returns

    # -- itself ------------------------------------------------------------------------------------

    def _accounts(self) -> list[str]:
        if time.monotonic() - self._asked_who >= WHO_EVERY:
            self._held = accounts(self._clouds)
            self._asked_who = time.monotonic()
        return self._held

    def _touch(self) -> None:
        if self._alive is not None:
            self._alive.touch()

    def _once(self, word: str) -> None:
        """Say something, unless it was the last thing said."""
        if word != self._last_word:
            self._last_word = word
            self._say(word)


def _keys(given: str | None, file: str | None) -> list[str]:
    """Return the keys of the environment, or of the file that it names.

    Raises:
        AgentConfigError: There is none, or one does not look like a key.
    """
    text = given or ""
    if not text.strip() and file and Path(file).exists():
        try:
            text = Path(file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            msg = f"the file of {ENV_KEYS_FILE} can't be read: {exc}"
            raise AgentConfigError(msg) from None
    keys = list(dict.fromkeys(k for k in re.split(r"[\s,]+", text) if k))
    if not keys:
        msg = (
            f"no key: set {ENV_KEYS} to a key with the scope security.scan, or write it to "
            f"{file or f'a file and name that in {ENV_KEYS_FILE}'}. A project's Access page "
            "makes one. Several projects need one each, with a comma between them"
        )
        raise AgentConfigError(msg)
    for key in keys:
        check_key_format(key)
    return keys


def scanner_cmd(
    url: Annotated[
        str | None,
        typer.Option("--url", help="Server URL, such as https://sw.example.com.", envvar=ENV_URL),
    ] = None,
    clouds: Annotated[
        str,
        typer.Option(
            "--clouds",
            help="The clouds that this machine is signed in to: aws, azure, gcp.",
            envvar=ENV_CLOUDS,
            metavar="LIST",
        ),
    ] = "aws",
    environment: Annotated[
        str,
        typer.Option(
            "--environment",
            help="The environment that this machine is signed in to, such as prod. It then reads "
            "for this one only. Without it: for every environment that has no reading of its own.",
            envvar=ENV_ENVIRONMENT,
            metavar="NAME",
        ),
    ] = "",
    ca_bundle: Annotated[
        Path | None,
        typer.Option(
            "--ca-bundle",
            help="PEM file of certificate authorities to trust, for a private CA.",
            envvar=ENV_CA_BUNDLE,
        ),
    ] = None,
    alive: Annotated[
        Path | None,
        typer.Option("--alive", help="Touch this file while it works, for a health check."),
    ] = None,
    logs: Annotated[
        str | None,
        typer.Option(
            "--logs",
            help="Also have GVA read flow logs, load balancer logs and CloudTrail of AWS from this "
            "bucket. Only counts and the names of those who changed something are sent.",
            envvar=ENV_LOGS,
            metavar="FOLDER|s3://...",
        ),
    ] = None,
    logs_days: Annotated[
        int,
        typer.Option(
            "--logs-days",
            help="With --logs: read this many days back.",
            envvar=ENV_LOGS_DAYS,
            min=1,
            max=30,
        ),
    ] = 7,
    once: Annotated[bool, typer.Option("--once", help="Do what waits now, and end.")] = False,
) -> None:
    """Read the running cloud whenever the server asks for it, until it is stopped.

    Needs cloudg and a sign-in to the cloud that may only read. The keys, one per project, come
    from STACKWEIGHT_SCANNER_KEYS or the file that STACKWEIGHT_SCANNER_KEYS_FILE names.
    """
    try:
        named = [c for c in re.split(r"[\s,]+", clouds) if c]
        if not named or not set(named) <= {"aws", "azure", "gcp"}:
            msg = "--clouds takes aws, azure and gcp"
            raise AgentConfigError(msg)
        if len(environment) > 100:
            msg = "--environment takes a name of at most 100 characters"
            raise AgentConfigError(msg)
        if not url:
            msg = f"no server URL: pass --url or set {ENV_URL}"
            raise AgentConfigError(msg)
        config = AgentConfig.model_validate(
            {"url": url, "project_id": _NOBODY, "ca_bundle": ca_bundle, "inside": True}
        )
        found = _keys(os.environ.get(ENV_KEYS), os.environ.get(ENV_KEYS_FILE))
        clients = [ScannerClient(config, key) for key in found]
    except ValidationError:
        typer.echo("error: the server URL is not valid", err=True)
        raise typer.Exit(code=2) from None
    except AgentConfigError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=exc.exit_code) from None
    scanner = Scanner(
        clients,
        named,
        say=lambda word: typer.echo(word, err=True),
        alive=alive,
        logs=(logs, logs_days) if logs else None,
        environment=environment.strip(),
    )

    def stop(_number: int, _frame: object) -> None:
        raise KeyboardInterrupt  # out of a wait, or out of a scan, which the next start takes up

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        if once:
            scanner.turn()
        else:
            scanner.run()
    except KeyboardInterrupt:
        typer.echo("stopped", err=True)
    finally:
        for client in clients:
            client.close()
