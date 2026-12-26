"""Measure HAProxy and NGINX in front of small servers, and compare with two predictions.

Three containers of ``app.py`` have a core each and do CPU work, one request after the other. In
front of them is a real balancer that takes turns, counts requests, picks two or weighs, or whose
servers join, leave, warm up or die while load comes. The same is asked of Stackweight, with a
definition as a user would write it, and of the simulator that the test matrix takes for the truth
(``support/fleet.py``), so that both are checked against the real thing.

    cd tools/realism
    PYTHONPATH=../../packages/core/tests uv run python balancers.py --json balancers.json

See ``README.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import shutil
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
from loadgen import Sample, run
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


_HEALTH: Final = {"every": f"{CHECKS_S}s", "fails_after": FAILS, "joins_after": 1,
                  "timeout": "500ms"}  # fmt: skip
CASES: Final = (
    Case("HAProxy, in turn", "haproxy", "balance roundrobin", "round_robin", _of("round_robin")),
    Case("HAProxy, fewest requests", "haproxy", "balance leastconn", "least_requests",
         _of("least_requests")),
    Case("HAProxy, better of two", "haproxy", "balance random(2)", "two_choices",
         _of("two_choices")),
    Case("HAProxy, at random", "haproxy", "balance random(1)", "random", _of("random")),
    Case("NGINX, in turn", "nginx", "", "round_robin", _of("round_robin")),
    Case("NGINX, fewest requests", "nginx", "least_conn;", "least_requests", _of("least_requests")),
    Case("NGINX, better of two", "nginx", "random two least_conn;", "two_choices",
         _of("two_choices")),
    Case("HAProxy, weights 2, 1 and 1", "haproxy", "balance roundrobin", "round_robin",
         _of("round_robin", weights={"a": 2, "b": 1, "c": 1}), 0.6, (2, 1, 1)),
    Case("HAProxy, one joins and leaves", "haproxy", "balance roundrobin", "round_robin",
         _of("round_robin"), 0.95, third="joins"),
    Case("HAProxy, one warms up", "haproxy", "balance roundrobin", "round_robin",
         _of("round_robin", slow_start="20s"), 0.95, third="warms up"),
    Case("HAProxy, one dies", "haproxy", "balance roundrobin", "round_robin",
         _of("round_robin", health=_HEALTH), 0.55, third="dies"),
)  # fmt: skip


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
        lines = "\n".join(
            f"  server s{n} {address}:8000 weight {10 * weight}{check}"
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
        """Take the power from the third server."""
        docker("kill", f"{self.id}-api2")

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


@dataclass
class Result:
    """What one case gave: the real thing, the simulator, Stackweight."""

    case: str
    rate: float
    cost_ms: float
    wait_ms: float
    measured: dict[str, float] = field(default_factory=dict)
    simulated: dict[str, float] = field(default_factory=dict)
    predicted: dict[str, float] = field(default_factory=dict)
    runs: list[dict[str, float]] = field(default_factory=list)
    disturbed: list[str] = field(default_factory=list)


def _whole(used: Sequence[float]) -> float:
    """Add up what can still be read; a dead container's time can't."""
    return math.fsum(u for u in used if not math.isnan(u))


def _figures(sample: Sample, taken: Sequence[float]) -> dict[str, float]:
    whole = _whole(taken)
    return {
        "mean": sample.mean,
        "p95": sample.quantile(0.95),
        "failed": sample.failed / max(len(sample.took) + sample.failed, 1),
        "first": taken[0] / whole,
        "third": 0.0 if math.isnan(taken[2]) else taken[2] / whole,
        "worst": _worst(sample.started, sample.took),
        "late": sample.late_ms,
    }


def _worst(started: Sequence[float], took: Sequence[float]) -> float:
    """Return the worst average of three seconds, in milliseconds."""
    parts: dict[int, list[float]] = {}
    for due, ms in zip(started, took, strict=True):
        parts.setdefault(int(due / 3), []).append(ms)
    return max(statistics.fmean(p) for p in parts.values()) if parts else float("nan")


def _acts(case: Case, farm: Farm) -> list[tuple[float, Callable[[], None]]]:
    if case.third == "dies":
        return [(JOINS_S, farm.kill)]
    if case.third == "joins":
        return [(JOINS_S, lambda: farm.third("ready")), (LEAVES_S, lambda: farm.third("drain"))]
    if case.third == "warms up":
        return [(JOINS_S, lambda: farm.third("ready"))]
    return []


def play(farm: Farm, rate: float, seconds: float, seed: int, skip: float) -> dict[str, float]:
    """Send a steady load while the case happens to the third server."""
    if farm.case.third in ("joins", "warms up"):
        farm.third("maint")
        time.sleep(1)
    before = farm.cpu_ms()
    timers = [threading.Timer(when, act) for when, act in _acts(farm.case, farm)]
    for timer in timers:
        timer.start()
    sample = asyncio.run(run(farm.host, 8000, "/cpu", lambda _: rate, rate, seconds, skip=skip,
                             seed=seed, timeout=20))  # fmt: skip
    for timer in timers:
        timer.join()
    used = [b - a for a, b in zip(before, farm.cpu_ms(), strict=True)]
    return _figures(sample, used) | {"cost_ms": _whole(used) / sample.sent}


def measure_cost(farm: Farm) -> tuple[float, float]:
    """Return the CPU time of a request and the rest of its way, at a load without queues."""
    before = farm.cpu_ms()
    sample = asyncio.run(run(farm.host, 8000, "/cpu", lambda _: 15.0, 15.0, 12, skip=1, seed=1))
    cost = sum(b - a for a, b in zip(before, farm.cpu_ms(), strict=True)) / max(sample.sent, 1)
    return cost, max(sample.quantile(0.5) - 0.92 * cost, 0.1)


def _varies(cost_ms: float) -> float:
    """Return the spread of a request's work: only the asked part of it varies."""
    return SPREAD * min(CPU_MS / cost_ms, 1.0)


def simulate(case: Case, rate: float, cost: tuple[float, float], seconds: float,
             skip: float) -> dict[str, float]:  # fmt: skip
    """Play the case with the simulator of the test matrix."""
    every = []
    for seed in range(6):
        world = World(seed)
        balancer = Balancer(
            case.how if len(set(case.weights)) == 1 else "random",
            checks_every=CHECKS_S if case.third == "dies" else 0.0, fails_after=FAILS,
            timeout=0.5 if case.third == "dies" else 0.0,
            slow_start=20.0 if case.third == "warms up" else 0.0,
        )  # fmt: skip
        starts = SERVERS - (case.third in ("joins", "warms up"))
        fleet = Fleet(world, count=starts, cores=1, work=cost[0] / 1000, wait=cost[1] / 1000,
                      waiting=100_000, spread=_varies(cost[0]), in_order=True,
                      balancer=balancer)  # fmt: skip
        if len(set(case.weights)) > 1:
            _weighted(fleet, case.weights)
        if starts < SERVERS:
            world.at(JOINS_S, lambda f=fleet: f.launch(1))  # type: ignore[misc]
        if case.third == "joins":
            world.at(LEAVES_S, lambda f=fleet: f.remove(1))  # type: ignore[misc]
        if case.third == "dies":
            world.at(JOINS_S, lambda f=fleet: f.lose(f.known[-1:]))  # type: ignore[misc]
        counted = Counted(begun=skip)
        world.arrivals(lambda _: rate, rate, seconds,
                       lambda f=fleet, c=counted: f.world.start(f.request(c)))  # fmt: skip
        world.run(seconds + 30)
        taken = [m.taken for m in fleet.machines]
        every.append({
            "mean": 1000 * counted.mean,
            "p95": 1000 * counted.quantile(0.95),
            "failed": counted.failed / counted.offered,
            "first": taken[0] / sum(taken),
            "third": taken[2] / sum(taken),
            "worst": _worst(counted.started, [1000 * t for t in counted.times]),
        })  # fmt: skip
    return {key: statistics.fmean(e[key] for e in every) for key in every[0]}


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


def predict(case: Case, rate: float, cost: tuple[float, float], seconds: float, skip: float,
            predictor: Predictor) -> dict[str, float]:  # fmt: skip
    """Ask Stackweight."""
    timeline = given(predictor.ask(definition(case, rate, cost, seconds)).timeline)
    action = timeline.actions[0]
    rows = [r for r in zip(timeline.times_s, action.offered_per_s, action.error_rate,
                           action.mean_ms, action.p95_ms, strict=True) if r[0] >= skip]  # fmt: skip
    came = sum(o for _, o, *_ in rows)
    served = [(t, o * (1 - e), m, p) for t, o, e, m, p in rows]
    parts: dict[int, list[tuple[float, float]]] = {}
    for t, s, m, _ in served:
        parts.setdefault(int(t / 3), []).append((s, m))
    return {
        "mean": sum(s * m for _, s, m, _ in served) / sum(s for _, s, *_ in served),
        "p95": sum(s * p for _, s, _, p in served) / sum(s for _, s, *_ in served),
        "failed": sum(o * e for _, o, e, *_ in rows) / came,
        "worst": max(sum(s * m for s, m in p) / sum(s for s, _ in p) for p in parts.values()),
    }


def _session(
    case: Case, farm: Farm, plays: Sequence[int], options: argparse.Namespace, watch: Watch,
    result: Result,
) -> None:  # fmt: skip
    """Play a case on one farm until there are enough runs that nothing disturbed."""
    seconds, skip = _length(case, options)
    cost, wait = measure_cost(farm)
    there = 2 if case.third in ("joins", "warms up") else SERVERS
    # The server with the largest weight is the first to be full.
    equal = min(there, sum(case.weights) / max(case.weights))
    rate = case.use * equal * 1000 / cost
    for n in plays:
        begun = time.monotonic()
        own = sum(os.times()[:4]) + _whole(farm.cpu_ms()) / 1000
        watch.begin()
        seen = play(farm, rate, seconds, 100 + n, skip)
        used = sum(os.times()[:4]) + _whole(farm.cpu_ms()) / 1000 - own
        # The balancer's own CPU time counts as part of the measurement: a tenth of a CPU.
        noise = watch.end(max(used, 0.0) + 0.1 * (time.monotonic() - begun), seen["late"])
        if noise.reasons and n < options.retries:
            continue
        if noise.reasons:
            result.disturbed.append(f"run {n}: {', '.join(noise.reasons)}")
        result.runs.append(seen | {"rate": rate, "wait_ms": wait})
        if len(result.runs) == options.repeats:
            return


def _length(case: Case, options: argparse.Namespace) -> tuple[float, float]:
    """Return how long a run is, and how much of its start doesn't count."""
    seconds = options.seconds if case.third == "stays" else WHOLE_S
    return seconds, min(options.warm, seconds / 4)


def measure(case: Case, options: argparse.Namespace, parent: str | None, watch: Watch,
            predictor: Predictor) -> Result:  # fmt: skip
    """Run one case."""
    result = Result(case.name, 0.0, 0.0, 0.0)
    plays = range(options.repeats + options.retries)
    # A server that has died is gone, so each run of that case needs new ones.
    for part in [[n] for n in plays] if case.third == "dies" else [list(plays)]:
        if len(result.runs) < options.repeats:
            with Farm(case, parent) as farm:
                _session(case, farm, part, options, watch, result)
    middle = {k: statistics.median(r[k] for r in result.runs) for k in result.runs[0]}
    # What a request cost in the runs, not before them: a virtual machine changes its speed.
    now = (middle["cost_ms"], middle["wait_ms"])
    result.rate, result.cost_ms, result.wait_ms = middle["rate"], *now
    result.measured = middle
    seconds, skip = _length(case, options)
    result.simulated = simulate(case, middle["rate"], now, seconds, skip)
    try:
        result.predicted = predict(case, middle["rate"], now, seconds, skip, predictor)
    except DefinitionError as exc:  # a definition that this version does not know yet
        print(f"{case.name}: {exc}", file=sys.stderr)  # noqa: T201
    return result


def markdown(results: Sequence[Result]) -> str:
    """Return one table: what was measured, and how far off the two others are."""
    lines = ["| Balancer | Requests/s | Figure | Measured | Simulator | Stackweight |",
             "| --- | --- | --- | --- | --- | --- |"]  # fmt: skip
    for r in results:
        # What a dead container used can't be read any more.
        names = ("mean", "p95", "worst", "failed", *(() if r.case.endswith("dies")
                                                     else ("first", "third")))  # fmt: skip
        for name in names:
            real = r.measured[name]
            cells = []
            for other in (r.simulated, r.predicted):
                value = other.get(name)
                if value is None:
                    cells.append("-")
                elif name in ("mean", "p95", "worst"):
                    cells.append(f"{value:.1f} ms ({value / real - 1:+.0%})")
                else:
                    cells.append(f"{value:.1%}")
            unit = f"{real:.1f} ms" if name in ("mean", "p95", "worst") else f"{real:.1%}"
            lines.append(f"| {r.case} | {r.rate:.0f} | {name} | {unit} | {' | '.join(cells)} |")
    noisy = [f"- {r.case}, {what}" for r in results for what in r.disturbed]
    return "\n".join([*lines, *(["", "Disturbed, so not to be trusted:", "", *noisy]
                               if noisy else [])]) + "\n"  # fmt: skip


def main() -> None:
    """Run the cases asked for and print the table."""
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0] if __doc__ else "")
    parser.add_argument("--seconds", type=float, default=60, help="length of a steady run")
    parser.add_argument("--warm", type=float, default=5, help="seconds at its start left out")
    parser.add_argument("--repeats", type=int, default=3, help="runs per case; the median counts")
    parser.add_argument("--retries", type=int, default=1, help="disturbed runs to play again")
    parser.add_argument("--only", default="", help="only the cases with this in their name")
    parser.add_argument("--anyway", action="store_true", help="measure on a busy machine as well")
    parser.add_argument("--json", type=Path, help="also write everything measured to this file")
    options = parser.parse_args()
    watch = Watch()
    calm = settle(watch)
    if calm.reasons and not options.anyway:
        parser.exit(2, f"This machine is too busy to measure on: {', '.join(calm.reasons)}.\n")
    predictor, priority, results = Predictor(), Priority(), []
    try:
        for case in CASES:
            if options.only in case.name:
                results.append(measure(case, options, priority.parent, watch, predictor))
                if options.json:
                    text = json.dumps([asdict(r) for r in results], indent=2)
                    options.json.write_text(text + "\n", encoding="utf-8")
    finally:
        priority.leave()
    print(markdown(results))  # noqa: T201


if __name__ == "__main__":
    main()
