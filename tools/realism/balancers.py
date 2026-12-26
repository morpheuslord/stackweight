"""Measure HAProxy and NGINX in front of small servers, and compare with two predictions.

Three containers of ``app.py`` have a core each and do CPU work, one request after the other. In
front of them is a real balancer that takes turns, counts requests, picks two or weighs, or whose
servers join, leave, warm up or die while load comes. The same is asked of Stackweight, with a
definition as a user would write it, and of the simulator that the test matrix takes for the truth
(``support/fleet.py``), so that both are checked against the real thing.

    cd tools/realism
    PYTHONPATH=../../packages/core/tests uv run python balancers.py --json balancers.json

Each run is compared with what its own requests cost, because a virtual machine changes its speed,
and the simulator gets requests at the same moments. See ``README.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import shutil
import signal
import socket
import statistics
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Any, Final, Self

import yaml
from app import SPREAD
from containers import HERE, PACKAGES, Priority, _run_docker, _usage_file, docker
from loadgen import Sample, due_times, run
from quiet import Watch, settle
from run import Predictor, given
from support.fleet import Balancer, Fleet
from support.shape_simulator import Counted, World

from stackweight.load.schema import DefinitionError

HAPROXY: Final = (
    "haproxy:3.2-alpine@sha256:b0277d2d1dd31051fc74fe5f81b3ed1c9df10046b43a5ec3cf7eb3ce1e7a7d62"
)
NGINX: Final = (
    "nginx:1.29-alpine@sha256:5616878291a2eed594aee8db4dade5878cf7edcb475e59193904b198d9b830de"
)
SERVERS: Final = 3
CPU_MS: Final = 10
JOINS_S, LEAVES_S, WHOLE_S = 15.0, 40.0, 55.0
"""When the third server joins, leaves or dies in a changing case, and how long that is played."""
CHECKS_S, FAILS = 2, 3
"""Seconds between two health checks, and how many have to fail."""
SEEDS: Final = 24
"""How often the simulator plays a run; only the work of the requests is another one each time."""
WINDOWS: Final[dict[str, tuple[tuple[int, int], ...]]] = {
    "stays": (),
    "joins": ((5, 15), (15, 20), (20, 40), (40, 45), (45, 55)),
    "warms up": ((5, 15), (15, 20), (20, 25), (25, 30), (30, 35), (35, 55)),
    "dies": ((5, 15), (15, 25), (25, 55)),
}
"""Parts of a run in which a change happens that are looked at one by one, in seconds."""


@dataclass(frozen=True)
class Case:
    """One balancer and what happens to its servers.

    Attributes:
        name: Its name in the results.
        program: ``haproxy`` or ``nginx``.
        method: The line of its configuration that says how it picks a server.
        how: The same for the simulator.
        balancing: The same for Stackweight.
        use: The load as a share of what the servers there do.
        weights: Weights of the servers.
        third: What the third server does: ``stays``, ``joins`` and then ``leaves``, ``warms up``
            or ``dies``.
    """

    name: str
    program: str
    method: str
    how: str
    balancing: dict[str, Any]
    use: float = 0.8
    weights: tuple[int, ...] = (1, 1, 1)
    third: str = "stays"


def _of(algorithm: str, **more: Any) -> dict[str, Any]:  # noqa: ANN401
    return {"algorithm": algorithm, "balancers": 1, **more}


TIMEOUT_S: Final = 0.5
"""Seconds a check waits. HAProxy counts its interval from the end of a check, so those that fail
are this much further apart."""
_HEALTH: Final = {"every": f"{CHECKS_S + TIMEOUT_S}s", "fails_after": FAILS, "joins_after": 1,
                  "timeout": f"{TIMEOUT_S}s"}  # fmt: skip
CASES: Final = (
    Case("HAProxy, in turn", "haproxy", "balance roundrobin", "round_robin", _of("round_robin")),
    Case("HAProxy, fewest requests", "haproxy", "balance leastconn", "least_requests",
         _of("least_requests")),
    Case("HAProxy, better of two", "haproxy", "balance random(2)", "two_choices",
         _of("two_draws")),
    Case("HAProxy, at random", "haproxy", "balance random(1)", "random", _of("random")),
    Case("NGINX, in turn", "nginx", "", "round_robin", _of("round_robin")),
    Case("NGINX, fewest requests", "nginx", "least_conn;", "least_requests", _of("least_requests")),
    Case("NGINX, better of two", "nginx", "random two least_conn;", "two_choices",
         _of("two_choices")),
    Case("NGINX, weights 2, 1 and 1", "nginx", "", "round_robin",
         _of("round_robin", weights={"a": 2, "b": 1, "c": 1}), 0.6, (2, 1, 1)),
    Case("HAProxy, weights 2, 1 and 1", "haproxy", "balance roundrobin", "round_robin",
         _of("round_robin", weights={"a": 2, "b": 1, "c": 1}), 0.6, (2, 1, 1)),
    Case("HAProxy, one joins and leaves", "haproxy", "balance roundrobin", "round_robin",
         _of("round_robin"), 0.85, third="joins"),
    Case("HAProxy, one warms up", "haproxy", "balance roundrobin", "round_robin",
         _of("round_robin", slow_start="20s"), 0.85, third="warms up"),
    Case("HAProxy, one dies", "haproxy", "balance roundrobin", "round_robin",
         _of("round_robin", health=_HEALTH), 0.55, third="dies"),
)  # fmt: skip


@dataclass(frozen=True)
class Look:
    """What HAProxy says at one moment.

    Attributes:
        at: On the clock of :func:`time.perf_counter`.
        up: Whether it gives each server requests.
        sent: Requests each server got so far.
    """

    at: float
    up: tuple[bool, ...]
    sent: tuple[int, ...]


class Farm:
    """Three servers, a core each, and a balancer in front of them."""

    def __init__(self, case: Case, parent: str | None) -> None:
        """Describe it; ``with`` starts it."""
        self.case, self.parent = case, parent
        self.id = f"swr-{uuid.uuid4().hex[:8]}"
        self.host = ""
        self.servers: list[str] = []
        self.folder = Path(tempfile.mkdtemp(prefix="swr-"))
        self._usage: list[Path] = []
        self._third = 0

    def _address(self, name: str) -> str:
        form = f'{{{{(index .NetworkSettings.Networks "{self.id}").IPAddress}}}}'
        return docker("inspect", "-f", form, f"{self.id}-{name}")

    def _run(self, name: str, *args: str) -> None:
        group = [f"--cgroup-parent={self.parent}"] if self.parent is not None else []
        docker("run", "-d", "--rm", *group, "--name", f"{self.id}-{name}", "--network", self.id,
               *args)  # fmt: skip

    def __enter__(self) -> Self:
        """Start everything and wait until the balancer answers."""
        docker("network", "create", self.id)
        try:
            for n in range(SERVERS):
                self._run(
                    f"api{n}", "--cpus=1", f"--cpuset-cpus={n + 1}", "-e", f"CPU_MS={CPU_MS}",
                    "-e", "PYTHONPATH=/packages", "-v", f"{PACKAGES}:/packages:ro",
                    "-v", f"{HERE}:/srv:ro", "-w", "/srv", "python:3.13-slim",
                    # Reached through the container's own private network; no port is published.
                    *("python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0"),  # noqa: S104  # nosec B104
                    *("--no-access-log", "--log-level", "warning"),
                )  # fmt: skip
            self.servers = [self._address(f"api{n}") for n in range(SERVERS)]
            self._usage = [_usage_file(f"{self.id}-api{n}") for n in range(SERVERS)]
            self._third = int(docker("inspect", "-f", "{{.State.Pid}}", f"{self.id}-api2"))
            self._balancer()
            self.host = self._address("front")
            self._answers()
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
        for name in ("front", *(f"api{n}" for n in range(SERVERS))):
            _run_docker("rm", "-f", f"{self.id}-{name}")
        _run_docker("network", "rm", self.id)
        shutil.rmtree(self.folder, ignore_errors=True)

    def _balancer(self) -> None:
        folder = self.folder
        folder.chmod(0o755)
        haproxy = self.case.program == "haproxy"
        (folder / ("haproxy.cfg" if haproxy else "nginx.conf")).write_text(
            self._haproxy() if haproxy else self._nginx(), encoding="utf-8"
        )
        if haproxy:
            self._run("front", "--cpuset-cpus=0", "-v", f"{folder}:/usr/local/etc/haproxy:ro",
                      HAPROXY)  # fmt: skip
        else:
            self._run("front", "--cpuset-cpus=0", "-v",
                      f"{folder / 'nginx.conf'}:/etc/nginx/nginx.conf:ro", NGINX)  # fmt: skip

    def _haproxy(self) -> str:
        slow = " slowstart 20s" if self.case.third == "warms up" else ""
        check = f" check inter {CHECKS_S}s fall {FAILS} rise 1{slow}"
        # A server gets 16 places on the ring that "balance random" draws from for each unit of its
        # weight (lb_chash.c); with few of them the servers' parts of it differ by a tenth and more.
        many = 256 // max(self.case.weights)
        lines = "\n".join(
            f"  server s{n} {address}:8000 weight {weight * many}{check}"
            for n, (address, weight) in enumerate(zip(self.servers, self.case.weights, strict=True))
        )
        return f"""global
  nbthread 1
  stats socket ipv4@*:9999 level admin
defaults
  mode http
  retries 0
  timeout connect 500ms
  timeout check 500ms
  timeout client 60s
  timeout server 60s
frontend front
  bind *:8000
  default_backend api
backend api
  {self.case.method}
{lines}
"""

    def _nginx(self) -> str:
        lines = "\n".join(f"    server {address}:8000 weight={weight} max_fails=0;"
                          for address, weight in zip(self.servers, self.case.weights,
                                                     strict=True))  # fmt: skip
        return f"""worker_processes 1;
events {{ worker_connections 4096; }}
http {{
  access_log off;
  upstream api {{
    zone api 64k;
    {self.case.method}
{lines}
    keepalive 64;
  }}
  server {{
    listen 8000;
    location / {{
      proxy_pass http://api;
      proxy_http_version 1.1;
      proxy_set_header Connection "";
    }}
  }}
}}
"""

    def _answers(self) -> None:
        for host in (*self.servers, self.host):
            for _ in range(120):
                try:
                    socket.create_connection((host, 8000), 1).close()
                    break
                except OSError:
                    time.sleep(0.25)
            else:
                raise RuntimeError(f"nothing answers at {host}")
        time.sleep(CHECKS_S * FAILS)

    def tell(self, command: str) -> str:
        """Send HAProxy a command."""
        with socket.create_connection((self.host, 9999), 2) as line:
            line.sendall(f"{command}\n".encode())
            return b"".join(iter(lambda: line.recv(65536), b"")).decode().strip()

    def third(self, state: str) -> None:
        """Let the third server take requests (``ready``), finish what it has or stop."""
        said = self.tell(f"set server api/s2 state {state}")
        if said:
            raise RuntimeError(f"HAProxy says: {said}")

    def kill(self) -> None:
        """Take the power from the third server, at once."""
        os.kill(self._third, signal.SIGKILL)

    def counts(self) -> Look | None:
        """Read what HAProxy counted; NGINX has no such page."""
        if self.case.program != "haproxy":
            return None
        head, *rows = self.tell("show stat -1 4 -1").splitlines()
        names = head.lstrip("# ").split(",")
        rows = [dict(zip(names, row.split(","), strict=False)) for row in rows if row]
        return Look(time.perf_counter(), tuple(r["status"].startswith("UP") for r in rows),
                    tuple(int(r["stot"]) for r in rows))  # fmt: skip

    def cpu_ms(self) -> list[float]:
        """Return the CPU time that each server has used, in milliseconds."""
        out = []
        for path in self._usage:
            try:
                text = path.read_text(encoding="ascii")
            except OSError:  # the server is gone
                out.append(float("nan"))
                continue
            whole = text.startswith("usage_usec")
            out.append(float(text.split()[1]) / 1000 if whole else float(text) / 1e6)
        return out


type Figures = dict[str, float]


@dataclass
class Result:
    """What one case gave.

    Attributes:
        case: Its name.
        use: The load as a share of what the servers there do.
        runs: For every run what was ``measured``, what the simulator says for its requests
            (``simulated``) and what Stackweight says for its load (``predicted``).
        disturbed: Runs that count although something disturbed the machine.
    """

    case: str
    use: float
    runs: list[dict[str, Figures]] = field(default_factory=list)
    disturbed: list[str] = field(default_factory=list)

    def of(self, who: str, name: str) -> float:
        """Return the average of a figure over the runs."""
        return statistics.fmean(run[who].get(name, float("nan")) for run in self.runs)

    def chance(self, name: str) -> float:
        """Return how far off the average of a measured figure may be: its standard error."""
        seen = [run["measured"][name] for run in self.runs]
        return statistics.stdev(seen) / math.sqrt(len(seen)) if len(seen) > 1 else float("nan")


@dataclass(frozen=True)
class Played:
    """One run of the real thing.

    Attributes:
        sample: Its requests.
        looks: What HAProxy said meanwhile, on the clock of the run; empty for NGINX.
        acts: When something happened to the third server, on that clock.
        used: CPU milliseconds of each server; none for one that has died.
    """

    sample: Sample
    looks: list[Look]
    acts: list[float]
    used: list[float]

    def shares(self, begin: float, end: float) -> list[float] | None:
        """Return the shares of the requests that the servers got in a part of the run."""
        if not self.looks:
            return None
        first, last = (min(self.looks, key=lambda x, t=t: abs(x.at - t)) for t in (begin, end))
        got = [b - a for a, b in zip(first.sent, last.sent, strict=True)]
        return [n / max(sum(got), 1) for n in got]

    @property
    def cost_ms(self) -> float:
        """The CPU time of a request, at the servers whose time can still be read."""
        there = [n for n, used in enumerate(self.used) if not math.isnan(used)]
        got = self.sample.sent
        if self.looks:
            got = sum(self.looks[-1].sent[n] - self.looks[0].sent[n] for n in there)
        return math.fsum(self.used[n] for n in there) / max(got, 1)


@dataclass(frozen=True)
class Run:
    """A run and what it was asked to be.

    Attributes:
        played: What happened.
        rate: Requests a second that were asked for.
        seed: That of the moments at which they were due.
        wait_ms: Time of a request that is no work of a server.
        seconds: Its length.
        skip: The part of it at the start that doesn't count.
    """

    played: Played
    rate: float
    seed: int
    wait_ms: float
    seconds: float
    skip: float


def _whole(used: Sequence[float]) -> float:
    """Add up what can still be read; a dead container's time can't."""
    return math.fsum(u for u in used if not math.isnan(u))


def _parts(case: Case, started: Sequence[float], took: Sequence[float],
           failed: Sequence[float]) -> Figures:  # fmt: skip
    """Return the average time and the failures in each part of a run."""
    out: Figures = {}
    for begin, end in WINDOWS[case.third]:
        here = [ms for at, ms in zip(started, took, strict=True) if begin <= at < end]
        lost = sum(begin <= at < end for at in failed)
        out[f"mean {begin}-{end} s"] = statistics.fmean(here) if here else float("nan")
        if case.third == "dies":
            out[f"failed {begin}-{end} s"] = lost / max(len(here) + lost, 1)
    return out


def _figures(case: Case, played: Played, rate: float, skip: float) -> Figures:
    sample = played.sample
    whole = _whole(played.used)
    shares = played.shares(skip, played.looks[-1].at if played.looks else 0.0) or [
        used / whole for used in played.used
    ]
    out = {
        "mean": sample.mean,
        "p95": sample.quantile(0.95),
        "failed": sample.failed / max(len(sample.took) + sample.failed, 1),
        "first": shares[0],
        "third": shares[2],
        "late": sample.late_ms,
    } | _parts(case, sample.started, sample.took, sample.failed_at)
    for begin, end in WINDOWS[case.third]:
        if (part := played.shares(begin, end)) is not None:
            out[f"third {begin}-{end} s"] = part[2]
    if case.third == "dies":
        died = played.acts[0]
        out["unnoticed s"] = next(
            (look.at - died for look in played.looks if look.at > died and not look.up[2]),
            float("nan"),
        )
        out["failing s"] = sample.failed / (rate / SERVERS)
    return out


def _acts(case: Case, farm: Farm) -> list[tuple[float, Callable[[], None]]]:
    if case.third == "dies":
        return [(JOINS_S, farm.kill)]
    if case.third == "joins":
        return [(JOINS_S, lambda: farm.third("ready")), (LEAVES_S, lambda: farm.third("drain"))]
    if case.third == "warms up":
        return [(JOINS_S, lambda: farm.third("ready"))]
    return []


def play(farm: Farm, rate: float, seconds: float, seed: int, skip: float) -> Played:
    """Send a steady load while the case happens to the third server."""
    if farm.case.third in ("joins", "warms up"):
        farm.third("maint")
        time.sleep(1)
    before = farm.cpu_ms()
    looks = [look for look in (farm.counts(),) if look is not None]
    done = threading.Event()
    acts: list[float] = []

    def follow() -> None:
        while looks and not done.wait(0.1):
            look = farm.counts()
            if look is not None:
                looks.append(look)

    def doing(act: Callable[[], None]) -> Callable[[], None]:
        def do() -> None:
            act()
            acts.append(time.perf_counter())

        return do

    timers = [threading.Timer(when, doing(act)) for when, act in _acts(farm.case, farm)]
    follower = threading.Thread(target=follow, daemon=True)
    for one in (follower, *timers):
        one.start()
    sample = asyncio.run(run(farm.host, 8000, "/cpu", lambda _: rate, rate, seconds, skip=skip,
                             seed=seed, timeout=20))  # fmt: skip
    for timer in timers:
        timer.join()
    done.set()
    follower.join()
    used = [b - a for a, b in zip(before, farm.cpu_ms(), strict=True)]
    return Played(
        sample,
        [Look(look.at - sample.begun, look.up, look.sent) for look in looks],
        [at - sample.begun for at in acts],
        used,
    )


def measure_cost(farm: Farm) -> tuple[float, float]:
    """Return the CPU time of a request and the rest of its way, at a load without queues."""
    before = farm.cpu_ms()
    sample = asyncio.run(run(farm.host, 8000, "/cpu", lambda _: 15.0, 15.0, 12, skip=1, seed=1))
    cost = sum(b - a for a, b in zip(before, farm.cpu_ms(), strict=True)) / max(sample.sent, 1)
    return cost, max(sample.quantile(0.5) - 0.92 * cost, 0.1)


def _varies(cost_ms: float) -> float:
    """Return the spread of a request's work: only the asked part of it varies."""
    return SPREAD * min(CPU_MS / cost_ms, 1.0)


def simulate(case: Case, moments: Sequence[float], acts: Sequence[float],
             cost: tuple[float, float], seconds: float, skip: float) -> Figures:  # fmt: skip
    """Play the case with the simulator of the test matrix, with requests at the same moments."""
    every = []
    for seed in range(SEEDS):
        world = World(seed)
        dies = case.third == "dies"
        balancer = Balancer(
            case.how if len(set(case.weights)) == 1 else "random",
            checks_every=CHECKS_S if dies else 0.0, fails_after=FAILS,
            timeout=TIMEOUT_S if dies else 0.0, twice="HAProxy" in case.name,
            slow_start=20.0 if case.third == "warms up" else 0.0,
        )  # fmt: skip
        starts = SERVERS - (case.third in ("joins", "warms up"))
        fleet = Fleet(world, count=starts, cores=1, work=cost[0] / 1000, wait=cost[1] / 1000,
                      waiting=100_000, spread=_varies(cost[0]), in_order=True,
                      balancer=balancer)  # fmt: skip
        if len(set(case.weights)) > 1:
            _weighted(fleet, case.weights)
        looks: list[Look] = []
        _changes(case, world, fleet, acts)
        for n in range(round(seconds * 10) + 1):
            world.at(n / 10, lambda f=fleet, x=looks: x.append(_seen(f)))  # type: ignore[misc]
        counted = Counted(begun=skip)
        for due in moments:
            world.at(due, lambda f=fleet, c=counted: f.world.start(f.request(c)))  # type: ignore[misc]
        world.run(seconds + 30)
        failed = [at for at in fleet.served.failed_at if at >= skip]
        counted.failed = len(failed)
        sample = Sample(
            started=counted.started, took=[1000 * t for t in counted.times], failed=len(failed),
            failed_at=failed, sent=len(moments),
        )  # fmt: skip
        taken = [float(n) for n in looks[-1].sent]
        rate = len(moments) / seconds
        every.append(_figures(case, Played(sample, looks, list(acts), taken), rate, skip))
    return {key: statistics.fmean(e[key] for e in every) for key in every[0]}


def _changes(case: Case, world: World, fleet: Fleet, acts: Sequence[float]) -> None:
    """Let happen to the third server what happened to the real one, at the same moment."""
    if case.third in ("joins", "warms up"):
        world.at(acts[0], lambda: fleet.launch(1))
    if case.third == "joins":
        world.at(acts[1], lambda: fleet.remove(1))
    if case.third == "dies":
        world.at(acts[0], lambda: fleet.lose(fleet.known[-1:]))


def _seen(fleet: Fleet) -> Look:
    """Return what HAProxy would say."""
    three = [*fleet.machines, *[None] * (SERVERS - len(fleet.machines))]
    return Look(fleet.world.now, tuple(m in fleet.known for m in three),
                tuple(0 if m is None else m.taken for m in three))  # fmt: skip


def _weighted(fleet: Fleet, weights: Sequence[int]) -> None:
    """Let the balancer take turns over each server as often as its weight says."""
    turns = [m for m, w in zip(fleet.machines, weights, strict=True) for _ in range(w)]
    order = turns[::2] + turns[1::2]
    state = [0]

    def pick(*_: object) -> Any:  # noqa: ANN401
        state[0] += 1
        return order[state[0] % len(order)]

    fleet.balancer.pick = pick  # type: ignore[method-assign]


def definition(case: Case, rate: float, cost: tuple[float, float], seconds: float) -> str:
    """Describe the case as a user would."""
    events = []
    if case.third in ("joins", "warms up"):
        events.append({"target": "aws_instance.api", "at": 0, "lasts": JOINS_S, "capacity": 2 / 3})
    if case.third == "joins":
        events.append({"target": "aws_instance.api", "at": LEAVES_S, "lasts": seconds - LEAVES_S,
                       "capacity": 2 / 3})  # fmt: skip
    if case.third == "dies":
        events.append({"target": "aws_instance.api", "at": JOINS_S, "lasts": seconds - JOINS_S,
                       "capacity": 2 / 3})  # fmt: skip
    return yaml.safe_dump(
        {
            "version": 1,
            "drivers": {"rate": {"kind": "count", "value": rate}},
            "services": {"network": {"kind": "api", "description": "The way and the client"}},
            "actions": {"request": {"rate": "drivers.rate", "request": {
                "at": "aws_instance.api", "steps": [
                    {"do": "compute", "time": f"{cost[0]:.4f}ms"},
                    {"do": "call", "to": "service.network", "wait": f"{cost[1]:.4f}ms"}]}}},
            "runtime": [{"target": "aws_instance.api", "instances": SERVERS, "vcpus": 1,
                         "order": "in_order", "variability": round(_varies(cost[0]), 3),
                         "balancing": case.balancing}],
            "clients": {"timeout": "20s", "waits": 0.3},
            "load_profile": {"kind": "steady", "duration": seconds, "step": 0.5,
                             "repeats": False, "events": events},
        },
        sort_keys=False,
    )  # fmt: skip


def _together(parts: Sequence[tuple[float, tuple[float, float, float]]]) -> float:
    """Return the 95th percentile of requests from times with percentiles of their own.

    That is no average of theirs: a few seconds with long queues hold all of the slowest requests.

    Args:
        parts: The share of the requests, and what 50, 95 and 99% of them stay under.
    """
    known = [math.log(1 - level) for level in (0.5, 0.95, 0.99)]

    def above(limit: float) -> float:
        total = 0.0
        for share, times in parts:
            n = 0 if limit < times[1] else 1
            wide = max(times[n + 1] - times[n], 1e-9)
            # Waits fall off exponentially, so the logarithm of what is left goes down evenly.
            left = known[n] + (known[n + 1] - known[n]) * (limit - times[n]) / wide
            total += share * math.exp(min(left, 0.0))
        return total

    low, high = 0.0, max(times[2] for _, times in parts)
    for _ in range(50):
        middle = (low + high) / 2
        low, high = (middle, high) if above(middle) > 0.05 else (low, middle)
    return high


def predict(case: Case, rate: float, cost: tuple[float, float], seconds: float, skip: float,
            predictor: Predictor) -> Figures:  # fmt: skip
    """Ask Stackweight."""
    timeline = given(predictor.ask(definition(case, rate, cost, seconds)).timeline)
    action, ones = timeline.actions[0], [1.0] * len(timeline.times_s)
    # A group that never changes isn't shown.
    pool = timeline.pools[0] if timeline.pools else None
    most = pool.busiest or ones if pool is not None else ones
    serving = pool.serving if pool is not None else [SERVERS * one for one in ones]
    levels = list(zip(action.p50_ms, action.p95_ms, action.p99_ms, strict=True))
    rows = list(zip(timeline.times_s, action.offered_per_s, action.error_rate, action.mean_ms,
                    levels, serving, most, strict=True))  # fmt: skip

    def over(begin: float, end: float) -> Figures:
        here = [r for r in rows if begin <= r[0] < end]
        came = math.fsum(o for _, o, *_ in here)
        good = [(o * (1 - e), m, p) for _, o, e, m, p, *_ in here]
        served = math.fsum(s for s, *_ in good)
        # The busiest instance has ``most`` times an average share. While one is new it is one of
        # the others, and the new one gets what they leave.
        new = [o * max(1 - (n - 1) * busy / n, 0.0) if n > SERVERS - 1 else 0.0
               for _, o, _, _, _, n, busy in here]  # fmt: skip
        return {
            "mean": math.fsum(s * m for s, m, _ in good) / served,
            "p95": _together([(s / served, p) for s, _, p in good]),
            "failed": math.fsum(o * e for _, o, e, *_ in here) / came,
            "third": math.fsum(new) / came,
        }

    out = over(skip, math.inf)
    if len(set(case.weights)) > 1:
        out |= {"first": most[-1] / SERVERS, "third": (1 - most[-1] / SERVERS) / 2}
    if case.third == "stays" and len(set(case.weights)) == 1:
        out["first"] = most[-1] / SERVERS
    if case.third == "dies":
        out.pop("third")
        out["failing s"] = SERVERS * math.fsum(r[2] for r in rows) * (rows[1][0] - rows[0][0])
        out["unnoticed s"] = out["failing s"]
    for begin, end in WINDOWS[case.third]:
        part = over(begin, end)
        for name in ("mean", "failed") if case.third == "dies" else ("mean", "third"):
            out[f"{name} {begin}-{end} s"] = part[name]
    return out


def _judge(case: Case, one: Run, predictor: Predictor) -> dict[str, Figures]:
    """Put a run beside what the two others say for what its requests cost."""
    played, seconds, skip = one.played, one.seconds, one.skip
    cost = (played.cost_ms, one.wait_ms)
    moments = due_times(one.seed, lambda _: one.rate, one.rate, seconds)
    sent = len([t for t in moments if t >= skip]) / (seconds - skip)
    acts = played.acts
    out = {
        "measured": _figures(case, played, sent, skip)
        | {"cost_ms": cost[0], "wait_ms": one.wait_ms, "rate": sent},
        "simulated": simulate(case, moments, acts, cost, seconds, skip),
        "predicted": {},
    }
    try:
        out["predicted"] = predict(case, sent, cost, seconds, skip, predictor)
    except DefinitionError as exc:  # a definition that this version does not know yet
        print(f"{case.name}: {exc}", file=sys.stderr)  # noqa: T201
    return out


def _session(
    case: Case, farm: Farm, plays: Sequence[int], options: argparse.Namespace, watch: Watch,
    result: Result, runs: list[Run],
) -> None:  # fmt: skip
    """Play a case on one farm until there are enough runs that nothing disturbed."""
    seconds, skip = _length(case, options)
    cost, wait = measure_cost(farm)
    there = 2 if case.third in ("joins", "warms up") else SERVERS
    # The server with the largest weight is the first to be full.
    equal = min(there, sum(case.weights) / max(case.weights))
    rate = result.use * equal * 1000 / cost
    for n in plays:
        begun = time.monotonic()
        own = sum(os.times()[:4])
        watch.begin()
        played = play(farm, rate, seconds, 100 + n, skip)
        # A server that has died used as much for each of its requests as the others.
        died = sum(math.isnan(used) for used in played.used)
        lost = died * (played.looks[-1].sent[2] - played.looks[0].sent[2]) if died else 0
        used = sum(os.times()[:4]) - own + (_whole(played.used) + lost * played.cost_ms) / 1000
        # The balancer's own CPU time counts as part of the measurement: a tenth of a CPU.
        noise = watch.end(used + 0.1 * (time.monotonic() - begun), played.sample.late_ms)
        if noise.reasons and n < options.retries:
            continue
        if noise.reasons:
            result.disturbed.append(f"run {n}: {', '.join(noise.reasons)}")
        runs.append(Run(played, rate, 100 + n, wait, seconds, skip))
        if len(runs) == options.repeats:
            return


def _length(case: Case, options: argparse.Namespace) -> tuple[float, float]:
    """Return how long a run is, and how much of its start doesn't count."""
    seconds = options.seconds if case.third == "stays" else WHOLE_S
    return seconds, min(options.warm, seconds / 4)


def measure(case: Case, options: argparse.Namespace, parent: str | None,
            watch: Watch) -> tuple[Result, list[Run]]:  # fmt: skip
    """Run one case; what the others say of it can wait until the machine is free again."""
    result = Result(case.name, options.use or case.use)
    runs: list[Run] = []
    plays = range(options.repeats + options.retries)
    # A server that has died is gone, so each run of that case needs new ones.
    for part in [[n] for n in plays] if case.third == "dies" else [list(plays)]:
        if len(runs) < options.repeats:
            with Farm(case, parent) as farm:
                _session(case, farm, part, options, watch, result, runs)
    return result, runs


def markdown(results: Sequence[Result]) -> str:
    """Return one table: what was measured, and how far off the two others are."""
    lines = ["| Balancer | Load | Figure | Measured | Simulator | Stackweight |",
             "| --- | --- | --- | --- | --- | --- |"]  # fmt: skip
    for r in results:
        for name in r.runs[0]["measured"]:
            if name in ("late", "cost_ms", "wait_ms", "rate"):
                continue
            real, chance = r.of("measured", name), r.chance(name)
            times = name.startswith(("mean", "p95"))
            cells = []
            for who in ("simulated", "predicted"):
                value = r.of(who, name)
                if math.isnan(value):
                    cells.append("-")
                elif times:
                    cells.append(f"{value:.1f} ms ({value / real - 1:+.0%})")
                else:
                    cells.append(f"{value:.1f} s" if name.endswith("g s") or name == "unnoticed s"
                                 else f"{value:.1%}")  # fmt: skip
            unit = (
                f"{real:.1f} ms (± {chance / real:.0%})" if times
                else f"{real:.1f} s (± {chance:.1f})" if name in ("failing s", "unnoticed s")
                else f"{real:.1%}"
            )  # fmt: skip
            lines.append(f"| {r.case} | {r.use:.0%} | {name} | {unit} | {' | '.join(cells)} |")
    noisy = [f"- {r.case}, {what}" for r in results for what in r.disturbed]
    return "\n".join([*lines, *(["", "Disturbed, so not to be trusted:", "", *noisy]
                               if noisy else [])]) + "\n"  # fmt: skip


def store(measured: Sequence[tuple[Result, list[Run]]], path: Path) -> None:
    """Write down every request of the runs, so that they can be judged again later."""
    text = json.dumps([
        {"case": r.case, "use": r.use, "disturbed": r.disturbed, "runs": [asdict(x) for x in runs]}
        for r, runs in measured
    ])  # fmt: skip
    path.write_text(text + "\n", encoding="utf-8")


def stored(paths: Sequence[Path]) -> list[tuple[Result, list[Run]]]:
    """Read what :func:`store` wrote."""
    out = []
    for path in paths:
        for one in json.loads(path.read_text(encoding="utf-8")):
            runs = []
            for x in one["runs"]:
                played = x.pop("played")
                played["sample"] = Sample(**played["sample"])
                played["looks"] = [
                    Look(look["at"], tuple(look["up"]), tuple(look["sent"]))
                    for look in played["looks"]
                ]
                runs.append(Run(Played(**played), **x))
            out.append((Result(one["case"], one["use"], [], one["disturbed"]), runs))
    return out


def main() -> None:
    """Run the cases asked for and print the table."""
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0] if __doc__ else "")
    parser.add_argument("--seconds", type=float, default=60, help="length of a steady run")
    parser.add_argument("--warm", type=float, default=5, help="seconds at its start left out")
    parser.add_argument("--repeats", type=int, default=3, help="runs per case; the average counts")
    parser.add_argument("--retries", type=int, default=1, help="disturbed runs to play again")
    parser.add_argument("--only", default="", help="only the cases with this in their name")
    parser.add_argument("--use", type=float, default=0.0, help="the load, when not the case's own")
    parser.add_argument("--anyway", action="store_true", help="measure on a busy machine as well")
    parser.add_argument("--raw", type=Path, help="only measure, and write every request here")
    parser.add_argument("--judge", type=Path, nargs="+", help="don't measure, read such files")
    parser.add_argument("--json", type=Path, help="also write all figures to this file")
    options = parser.parse_args()
    measured = stored(options.judge) if options.judge else _measured(parser, options)
    if options.raw and not options.judge:
        return
    predictor, results = Predictor(), []
    cases = {case.name: case for case in CASES}
    for result, runs in measured:
        result.runs = [_judge(cases[result.case], one, predictor) for one in runs]
        results.append(result)
    if options.json:
        text = json.dumps([asdict(r) for r in results], indent=2)
        options.json.write_text(text + "\n", encoding="utf-8")
    print(markdown(results))  # noqa: T201


def _measured(
    parser: argparse.ArgumentParser, options: argparse.Namespace
) -> list[tuple[Result, list[Run]]]:
    # The servers have the other cores for themselves.
    os.sched_setaffinity(0, {0})
    watch = Watch()
    calm = settle(watch)
    if calm.reasons and not options.anyway:
        parser.exit(2, f"This machine is too busy to measure on: {', '.join(calm.reasons)}.\n")
    priority, measured = Priority(), []
    try:
        for case in CASES:
            if options.only in case.name:
                measured.append(measure(case, options, priority.parent, watch))
                if options.raw:
                    store(measured, options.raw)
    finally:
        priority.leave()
    return measured


if __name__ == "__main__":
    main()
