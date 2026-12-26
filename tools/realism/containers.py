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


CPUS = {"api": 1, "db": 2}
"""The CPU that each measured machine has for itself."""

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


def _usage_file(container: str) -> Path:
    """Return the file in which the kernel counts a container's CPU time."""
    pid = docker("inspect", "-f", "{{.State.Pid}}", container)
    top = Path("/sys/fs/cgroup")
    for line in Path(f"/proc/{pid}/cgroup").read_text(encoding="utf-8").splitlines():
        _, controllers, path = line.split(":", 2)
        if "cpuacct" in controllers.split(","):
            return top / "cpuacct" / path.lstrip("/") / "cpuacct.usage"
        if not controllers and (top / path.lstrip("/") / "cpu.stat").is_file():
            return top / path.lstrip("/") / "cpu.stat"
    raise RuntimeError(f"no CPU time is counted for {container}")


class Stack:
    """The API, PostgreSQL and Redis, each with its own CPU limit."""

    def __init__(
        self,
        api_cpus: float,
        db_cpus: float,
        env: dict[str, str],
        parent: str | None = None,
        *,
        workers: int = 0,
        cache_mb: int = 0,
    ) -> None:
        """Describe the system; ``with`` starts it.

        Args:
            api_cpus: CPU limit of the API.
            db_cpus: CPU limit of the database.
            env: Settings of the application.
            parent: The control group to join.
            workers: Workers that are there from the start.
            cache_mb: Memory of the cache, beyond which it forgets; no limit when 0.
        """
        self.workers, self.cache_mb = 0, cache_mb
        self._first_workers = workers
        self.api_cpus, self.db_cpus, self.env, self.parent = api_cpus, db_cpus, env, parent
        self.id = f"swr-{uuid.uuid4().hex[:8]}"
        self.host = ""
        self._usage: dict[str, Path] = {}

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
                f"--cpuset-cpus={CPUS['db']}",
                "-e",
                "POSTGRES_HOST_AUTH_METHOD=trust",
                "postgres:16-alpine",
                *("-c", "max_parallel_workers_per_gather=0", "-c", "jit=off"),
            )
            forget = ("--maxmemory", f"{self.cache_mb}mb", "--maxmemory-policy", "allkeys-lru")
            self._run(
                "cache",
                "--cpuset-cpus=3",
                "redis:8-alpine",
                *(("redis-server", *forget) if self.cache_mb else ()),
            )
            self._ready("db", "pg_isready", "-h", "127.0.0.1", "-U", "postgres")
            self._run(
                "api",
                f"--cpus={self.api_cpus}",
                f"--cpuset-cpus={CPUS['api']}",
                *self._application(),
                "python:3.13-slim",
                # Reached through the container's own private network; no port is published.
                *("python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0"),  # noqa: S104  # nosec B104
                *("--no-access-log", "--log-level", "warning"),
            )
            template = f"{{{{(index .NetworkSettings.Networks {self.id!r}).IPAddress}}}}"
            self.host = docker("inspect", "-f", template.replace("'", '"'), f"{self.id}-api")
            probe = "import socket; socket.create_connection(('127.0.0.1', 8000), 1)"
            self._ready("api", "python", "-c", probe)
            for _ in range(self._first_workers):
                self.add_worker()
            self.workers_ready(self._first_workers)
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
        for name in (*(f"worker{n}" for n in range(self.workers)), "api", "cache", "db"):
            _run_docker("rm", "-f", f"{self.id}-{name}")
        docker("network", "rm", self.id)

    def _application(self) -> tuple[str, ...]:
        """Return the options that give a container this repository's code and packages."""
        settings = {
            "DB": f"postgresql://postgres@{self.id}-db/postgres",
            "CACHE": f"redis://{self.id}-cache",
            "PYTHONPATH": "/packages",
            **self.env,
        }
        return (
            *(part for k, v in settings.items() for part in ("-e", f"{k}={v}")),
            *("-v", f"{PACKAGES}:/packages:ro", "-v", f"{HERE}:/srv:ro", "-w", "/srv"),
        )

    def add_worker(self) -> None:
        """Start one more worker; it is ready a moment later."""
        name = f"worker{self.workers}"
        self.workers += 1
        self._run(
            name, "--cpuset-cpus=3", *self._application(), "python:3.13-slim", "python", "worker.py"
        )

    def _length(self, name: str) -> int:
        return int(docker("exec", f"{self.id}-cache", "redis-cli", "llen", name))

    def queued(self) -> int:
        """Return the jobs that wait for a worker."""
        return self._length("jobs")

    def ready_workers(self) -> int:
        """Return the workers that have started."""
        return self._length("ready")

    def workers_ready(self, count: int, patience_s: float = 60.0) -> float:
        """Wait until ``count`` workers have started and return how long that took."""
        begin = time.monotonic()
        while self.ready_workers() < count:
            if time.monotonic() - begin > patience_s:
                msg = "the workers did not start"
                raise RuntimeError(msg)
            time.sleep(0.1)
        return time.monotonic() - begin

    def missed(self) -> tuple[int, int]:
        """Return how often the application asked the cache, and how often in vain."""
        url = "http://127.0.0.1:8000/stats"
        script = f"import urllib.request as u; print(u.urlopen('{url}').read().decode())"
        asked, missed = docker("exec", f"{self.id}-api", "python", "-c", script).split()
        return int(asked), int(missed)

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
        """Return the CPU time a container has used so far, in milliseconds.

        It is read from outside. A command run in the container to read it would use CPU time
        there as well, and that would count as the application's.
        """
        if name not in self._usage:
            self._usage[name] = _usage_file(f"{self.id}-{name}")
        text = self._usage[name].read_text(encoding="ascii")
        if text.startswith("usage_usec"):
            return float(text.split()[1]) / 1000
        return float(text) / 1e6
