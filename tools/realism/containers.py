"""Start and stop the measured system with the Docker command line.

Every container gets a CPU quota and is pinned to a core of its own where there are enough, so
its capacity is known. Names start with ``swr-``; only those are removed.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess  # nosec B404  # runs Docker with arguments written in this file
import sys
import time
import uuid
from pathlib import Path
from types import TracebackType
from typing import Self

HERE = Path(__file__).parent
PACKAGES = next(p for p in sys.path if p.endswith("site-packages"))
"""The environment's own packages (the versions in ``uv.lock``), mounted read-only."""


GROUPS = Path("/sys/fs/cgroup/cpu")
"""Where control groups of version 1 set how the CPU is shared."""


class Priority:
    """Keeps other work on a busy machine from taking the cores that are measured.

    The containers and the load generator join one control group with the largest weight. Their
    own CPU limits still hold. Without control groups of version 1 or the right to change them
    nothing happens, and ``waited`` in the results shows how much the measurement suffered.
    """

    def __init__(self) -> None:
        """Join the group, if that is possible."""
        self.group = GROUPS / f"swr-{os.getpid()}"
        self.parent: str | None = None
        try:
            self.group.mkdir()
            (self.group / "cpu.shares").write_text("262144")
            (self.group / "generator").mkdir()
            (self.group / "generator" / "tasks").write_text(str(os.getpid()))
            self.parent = f"/{self.group.name}"
        except OSError:
            self.leave()

    def leave(self) -> None:
        """Go back to where this process was, and remove the group."""
        self.parent = None
        with contextlib.suppress(OSError):
            (GROUPS / "tasks").write_text(str(os.getpid()))
        for path in (self.group / "generator", self.group):
            with contextlib.suppress(OSError):
                path.rmdir()


def _run_docker(*args: str) -> subprocess.CompletedProcess[str]:
    program = shutil.which("docker")
    if program is None:
        raise RuntimeError("docker is not installed")
    command = [program, *args]
    return subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603


def docker(*args: str) -> str:
    """Run a Docker command and return its output."""
    done = _run_docker(*args)
    if done.returncode:
        msg = f"docker {args[0]}: {done.stderr.strip()}"
        raise RuntimeError(msg)
    return done.stdout.strip()


class Stack:
    """The API, PostgreSQL and Redis, each with its own CPU limit."""

    def __init__(
        self, api_cpus: float, db_cpus: float, env: dict[str, str], parent: str | None = None
    ) -> None:
        """Describe the system; ``with`` starts it."""
        self.api_cpus, self.db_cpus, self.env, self.parent = api_cpus, db_cpus, env, parent
        self.id = f"swr-{uuid.uuid4().hex[:8]}"
        self.host = ""

    def _run(self, name: str, *args: str) -> None:
        group = [f"--cgroup-parent={self.parent}"] if self.parent is not None else []
        name = f"{self.id}-{name}"
        docker("run", "-d", "--rm", *group, "--name", name, "--network", self.id, *args)

    def __enter__(self) -> Self:
        """Start everything and wait until the API answers."""
        docker("network", "create", self.id)
        try:
            self._run(
                "db",
                f"--cpus={self.db_cpus}",
                "--cpuset-cpus=2",
                "-e",
                "POSTGRES_HOST_AUTH_METHOD=trust",
                "postgres:16-alpine",
                *("-c", "max_parallel_workers_per_gather=0", "-c", "jit=off"),
            )
            self._run("cache", "--cpuset-cpus=3", "redis:8-alpine")
            self._ready("db", "pg_isready", "-h", "127.0.0.1", "-U", "postgres")
            settings = {
                "DB": f"postgresql://postgres@{self.id}-db/postgres",
                "CACHE": f"redis://{self.id}-cache",
                "PYTHONPATH": "/packages",
                **self.env,
            }
            self._run(
                "api",
                f"--cpus={self.api_cpus}",
                "--cpuset-cpus=1",
                *(part for k, v in settings.items() for part in ("-e", f"{k}={v}")),
                *("-v", f"{PACKAGES}:/packages:ro", "-v", f"{HERE}:/srv:ro", "-w", "/srv"),
                "python:3.13-slim",
                # Reached through the container's own private network; no port is published.
                *("python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0"),  # noqa: S104  # nosec B104
                *("--no-access-log", "--log-level", "warning"),
            )
            template = f"{{{{(index .NetworkSettings.Networks {self.id!r}).IPAddress}}}}"
            self.host = docker("inspect", "-f", template.replace("'", '"'), f"{self.id}-api")
            probe = "import socket; socket.create_connection(('127.0.0.1', 8000), 1)"
            self._ready("api", "python", "-c", probe)
        except BaseException:
            self.stop()
            raise
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Remove the containers and the network."""
        self.stop()

    def stop(self) -> None:
        """Remove what this object started."""
        for name in ("api", "cache", "db"):
            _run_docker("rm", "-f", f"{self.id}-{name}")
        docker("network", "rm", self.id)

    def _ready(self, name: str, *check: str) -> None:
        for _ in range(60):
            try:
                docker("exec", f"{self.id}-{name}", *check)
            except RuntimeError:
                time.sleep(0.5)
            else:
                return
        msg = f"{name} did not start: {docker('logs', '--tail', '20', f'{self.id}-{name}')}"
        raise RuntimeError(msg)

    def waited_ms(self) -> float:
        """Return how long the API and the database were ready to run but had to wait."""
        total = 0
        for name in ("api", "db"):
            for pid in docker("top", f"{self.id}-{name}", "-o", "pid").split()[1:]:
                for task in Path(f"/proc/{pid}/task").glob("*/schedstat"):
                    with contextlib.suppress(OSError):
                        total += int(task.read_text().split()[1])
        return total / 1e6

    def cpu_ms(self, name: str) -> float:
        """Return the CPU time a container has used so far, in milliseconds."""
        script = (
            "cat /sys/fs/cgroup/cpu.stat 2>/dev/null | grep usage_usec"
            " || cat /sys/fs/cgroup/cpuacct/cpuacct.usage"
        )
        text = docker("exec", f"{self.id}-{name}", "sh", "-c", script)
        if text.startswith("usage_usec"):
            return float(text.split()[1]) / 1000
        return float(text) / 1e6
