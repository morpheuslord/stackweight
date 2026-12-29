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

__all__ = ["Stopped", "accounts", "read_cloud"]

MAX_IMAGES: Final = 25
"""The most container images a full scan has Trivy look at."""
_LOOK_EVERY: Final = 0.5
_KIND: Final = 5.0
"""How long cloudg may take to end when it is asked to, in seconds."""
_IMAGE: Final = re.compile(r"(?=.*[/.])[\w][\w.:/@-]{1,300}")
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


def _environment() -> dict[str, str]:
    """Return what cloudg gets of the environment: the cloud's sign-in, and no key of ours."""
    return {k: v for k, v in os.environ.items() if not k.startswith("STACKWEIGHT_")}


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
    program = shutil.which("cloudg")
    if program is None:
        return None
    try:
        with Path(program).open("rb") as handle:
            first = handle.readline(500)
        python = Path(os.fsdecode(first[2:].strip()))
        if not first.startswith(b"#!") or not python.is_file():
            return None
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


def read_cloud(scope: Scope, watcher: Watcher, *, full: bool = False) -> LiveCloud:
    """Have cloudg read the account and return what the map needs of it.

    Args:
        scope: The clouds and regions.
        watcher: Told what happens, about twice a second.
        full: Also run Prowler, Checkov and Trivy. When they do not get through, the map is
            there all the same and says so.

    Raises:
        CloudgRun: cloudg is not installed or failed.
        CloudgError: It read nothing, or something nobody can read.
        Stopped: The watcher said so.
    """
    program = _program()
    with tempfile.TemporaryDirectory(prefix="stackweight-cloudg-") as name:
        out = Path(name) / "out"
        config = write_config(Path(name))
        _run(command(program, scope, config, out), "Reading the account", watcher)
        live = read_cloudg(out)
        if not full:
            return live
        said = "Running Prowler, Checkov and Trivy"
        line = full_command(program, scope, config, out, _images(out))
        try:
            _run(line, said, watcher)
            return read_cloudg(out)
        except (CloudgRun, CloudgError) as exc:
            missed = f"The full scan did not get through, so only cloudg's own part is here: {exc}"
            return live.model_copy(update={"missed": [missed[:900]]})


def _run(line: Sequence[str], step: str, watcher: Watcher) -> None:
    """Run cloudg to its end, or to the watcher's.

    Raises:
        CloudgRun: It could not be started or failed.
        Stopped: The watcher said so.
    """
    # Its log as JSON, one line each; what it paints for a terminal is not wanted.
    whole = [line[0], "--log-format", "json", *line[1:]]
    try:
        # The arguments are a list, and none of them is run by a shell.
        process = subprocess.Popen(  # noqa: S603  # nosec B603  # pylint: disable=consider-using-with
            whole,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env=_environment(),
            start_new_session=sys.platform != "win32",
        )
    except OSError as exc:
        msg = f"cloudg can't be started: {exc}"
        raise CloudgRun(msg) from None
    said: deque[str] = deque(maxlen=5)
    listener = threading.Thread(target=_listen, args=(process, said), daemon=True)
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


def _listen(process: subprocess.Popen[bytes], said: deque[str]) -> None:
    """Read what cloudg says, so that it never waits for us, and remember its last errors."""
    if process.stderr is None:  # pragma: no cover - it is a pipe
        return
    with process.stderr as lines:
        for raw in lines:
            text = _error(raw[:20_000].decode("utf-8", "replace").strip())
            if text:
                said.append(text)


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
