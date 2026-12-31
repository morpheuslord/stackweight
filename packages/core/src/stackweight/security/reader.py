"""One reading of the running cloud, from start to end, that somebody else can watch and stop.

Everything cloudg writes goes to a temporary folder that is deleted afterwards. What it says on
the way is not kept: only the last reason of a failure is, without secrets.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess  # nosec B404  # runs cloudg, found on the PATH, without a shell
import sys
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Final

from stackweight.hiding.values import hide_message
from stackweight.security.cloudg import CloudgError, read_cloudg
from stackweight.security.model import LiveCloud
from stackweight.security.running import (
    CLOUDG_INSTALL,
    CloudgRun,
    Scope,
    command,
    full_command,
    write_config,
)
from stackweight.security.sign_in import cloudg_python

__all__ = ["Stopped", "accounts", "read_cloud"]

MAX_IMAGES: Final = 25
"""The most container images a full scan has Trivy look at."""
_LOOK_EVERY: Final = 0.5
_KIND: Final = 5.0
"""How long cloudg may take to end when it is asked to, in seconds."""
_IMAGE: Final = re.compile(r"(?=.*[/.])[\w][\w.:/@-]{1,300}")
_PAINTED: Final = re.compile(r"([⊘✗⚠])\s+((?:Prowler|Checkov|Trivy|IAM linter)\b.*)")
"""A line on a scanner that was skipped or failed, as cloudg paints it."""
_FOUND: Final = re.compile(r"\[Prowler\] Exited with code 3 ")
"""Prowler ends with 3 when it found something, which is what it is there for."""
_WHO: Final = (
    "import boto3; from botocore.config import Config; "
    "c = Config(connect_timeout=5, read_timeout=5, retries={'max_attempts': 1}); "
    "print(boto3.client('sts', region_name='us-east-1', config=c).get_caller_identity()['Account'])"
)

Watcher = Callable[[str], bool]
"""Is told what happens now, every little while, and says whether to go on."""


class Stopped(Exception):  # nothing went wrong
    """Whoever watches said not to go on."""


def _program() -> str:
    found = shutil.which("cloudg")
    if found is None:
        msg = f"cloudg is not installed. Install it with: {CLOUDG_INSTALL}"
        raise CloudgRun(msg)
    return found


def _environment(given: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return what cloudg gets of the environment: the cloud's sign-in, and no key of ours.

    A setting that a compose file passes on empty is left out, because an empty profile is one
    that does not exist. ``given`` stands in for the environment of this program.
    """
    ours = ("STACKWEIGHT_",)
    clouds = ("AWS_", "AZURE_", "GOOGLE_")
    return {
        k: v
        for k, v in (os.environ if given is None else given).items()
        if not k.startswith(ours) and (v or not k.startswith(clouds))
    }


def accounts(clouds: Sequence[str]) -> list[str]:
    """Return the accounts that this machine is signed in to, such as ``aws:123456789012``.

    An account that nobody can name is ``aws:unknown``, so that two scanners that do not know
    where they are do not read at the same time either.
    """
    out = []
    for cloud in clouds:
        if cloud == "aws":
            found = _aws_account()
        elif cloud == "azure":
            found = os.environ.get("AZURE_SUBSCRIPTION_ID")
        else:
            found = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GCP_PROJECT_ID")
        out.append(f"{cloud}:{found or 'unknown'}")
    return out


def _aws_account() -> str | None:
    """Ask AWS who we are, with the AWS library that cloudg brings along."""
    python = cloudg_python()
    if python is None:
        return None
    try:
        # The Python that cloudg itself starts with, and a fixed text.
        done = subprocess.run(  # noqa: S603  # nosec B603
            [str(python), "-I", "-c", _WHO],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            env=_environment(),
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError):
        return None
    said = done.stdout.strip()
    return said if done.returncode == 0 and said.isdigit() else None


def read_cloud(
    scope: Scope,
    watcher: Watcher,
    *,
    full: bool = False,
    environment: Mapping[str, str] | None = None,
) -> LiveCloud:
    """Have cloudg read the account and return what the map needs of it.

    Args:
        scope: The clouds and regions.
        watcher: Told what happens, about twice a second.
        full: Also run Prowler, Checkov and Trivy. When they do not get through, the map is
            there all the same and says so.
        environment: What cloudg gets instead of this program's own environment.

    Raises:
        CloudgRun: cloudg is not installed or failed.
        CloudgError: It read nothing, or something nobody can read.
        Stopped: The watcher said so.
    """
    program = _program()
    with tempfile.TemporaryDirectory(prefix="stackweight-cloudg-") as name:
        out = Path(name) / "out"
        config = write_config(Path(name))
        _run(command(program, scope, config, out), "Reading the account", watcher, environment)
        live = read_cloudg(out)
        if not full:
            return live
        said = "Running Prowler, Checkov and Trivy"
        line = full_command(program, scope, config, out, _images(out))
        try:
            left = _run(line, said, watcher, environment)
            return read_cloudg(out).model_copy(update={"missed": left})
        except (CloudgRun, CloudgError) as exc:
            missed = f"The full scan did not get through, so only cloudg's own part is here: {exc}"
            return live.model_copy(update={"missed": [missed[:900]]})


def _run(
    line: Sequence[str], step: str, watcher: Watcher, environment: Mapping[str, str] | None
) -> list[str]:
    """Run cloudg to its end, or to the watcher's. Returns which scanners did not look, and why.

    Raises:
        CloudgRun: It could not be started or failed.
        Stopped: The watcher said so.
    """
    # Its log as JSON, one line each, between the lines that it paints for a terminal.
    whole = [line[0], "--log-format", "json", *line[1:]]
    try:
        # The arguments are a list, and none of them is run by a shell.
        process = subprocess.Popen(  # noqa: S603  # nosec B603  # pylint: disable=consider-using-with
            whole,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env={**_environment(environment), "COLUMNS": "400", "NO_COLOR": "1"},
            start_new_session=sys.platform != "win32",
        )
    except OSError as exc:
        msg = f"cloudg can't be started: {exc}"
        raise CloudgRun(msg) from None
    said: deque[str] = deque(maxlen=5)
    left: dict[str, None] = {}
    listener = threading.Thread(target=_listen, args=(process, said, left), daemon=True)
    listener.start()
    try:
        while process.poll() is None:
            if not watcher(step):
                raise Stopped
            time.sleep(_LOOK_EVERY)
    finally:
        _end(process)
        listener.join(_KIND)
    if process.returncode:
        why = f": {said[-1]}" if said else ""
        msg = f"cloudg ended with status {process.returncode}{why}"
        raise CloudgRun(msg)
    return list(left)[:10]


def _listen(process: subprocess.Popen[bytes], said: deque[str], left: dict[str, None]) -> None:
    """Read what cloudg says, so that it never waits for us, and remember what went wrong."""
    if process.stdout is None:  # pragma: no cover - it is a pipe
        return
    with process.stdout as lines:
        for raw in lines:
            line = raw[:20_000].decode("utf-8", "replace").strip()
            text = _error(line)
            if text:
                said.append(text)
            scanner = _left_out(line)
            if scanner:
                left[scanner] = None


def _left_out(line: str) -> str | None:
    """Return which scanner did not look, and why; ``None`` for every other line.

    cloudg goes on without a scanner that is missing or fails and still ends well, so only what
    it says tells that nobody looked.
    """
    painted = _PAINTED.fullmatch(line)
    if painted is not None:
        why = painted[2]
    else:
        try:
            row = json.loads(line)
            why, bad = str(row["message"]), row["level"] in ("WARNING", "ERROR", "CRITICAL")
            if not bad or not str(row["logger"]).startswith("cloudg.scanners."):
                return None
        except (ValueError, KeyError, TypeError):
            return None
        if _FOUND.match(why):
            return None
    return f"Not every scanner looked. {hide_message(why)[:300]}"


def _error(line: str) -> str | None:
    """Return the message of an error in cloudg's log, without secrets; ``None`` for the rest."""
    try:
        row = json.loads(line)
    except ValueError:  # an exception that ended it, which comes last
        row = (
            {"level": "ERROR", "message": line}
            if re.match(r"[\w.]+(Error|Exception)\b", line)
            else {}
        )
    if not isinstance(row, Mapping) or row.get("level") not in ("ERROR", "CRITICAL"):
        return None
    return hide_message(str(row.get("message", "")))[:600]


def _end(process: subprocess.Popen[bytes]) -> None:
    """End cloudg and what it started, first kindly."""
    if process.poll() is not None:
        return
    for number in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
        try:
            if sys.platform == "win32":
                process.kill()
            else:
                os.killpg(process.pid, number)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            process.wait(_KIND)
        except subprocess.TimeoutExpired:
            continue
        return


def _images(out: Path) -> list[str]:
    """Return the container images that run, as the map names them."""
    try:
        held = json.loads((out / "inventory-map.json").read_bytes())
    except (OSError, ValueError):
        return []
    assets = held.get("assets") if isinstance(held, Mapping) else None
    found = dict.fromkeys(_named(assets if isinstance(assets, list) else []))
    return sorted(found)[:MAX_IMAGES]


def _named(value: object) -> Iterator[str]:
    stack = [value]
    while stack:
        one = stack.pop()
        if isinstance(one, list):
            stack.extend(one)
        elif isinstance(one, Mapping):
            for key, held in one.items():
                if key in ("image", "image_uri") and isinstance(held, str):
                    if _IMAGE.fullmatch(held):
                        yield held
                else:
                    stack.append(held)
