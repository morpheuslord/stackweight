"""A discrete-event simulator that plays single requests through small systems.

It is the referee for the load model, so it shares nothing with it: no formula, no import, only
the same description of a system. Requests arrive one by one at random, take turns on servers
or share a CPU, wait for other services, hold workers, meet quotas, are refused, are tried
again; machines are launched when a late average metric has been too high for long enough. What
it reports is counted, not computed.
"""

from __future__ import annotations

import heapq
import itertools
import math
import random
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class Work:
    """A step that keeps a server busy: at a machine of ``group``, for ``mean`` seconds."""

    group: str
    mean: float
    cv: float = 1.0


@dataclass
class Pause:
    """A step that only takes time."""

    mean: float
    cv: float = 0.5


@dataclass
class Machines:
    """A group of equal machines.

    ``shared`` machines divide their CPUs among the requests present; others serve in order.
    ``workers`` limits the requests a machine takes at once, over all their steps.
    ``connections`` names another group and how many requests of one machine may be there.
    """

    count: int
    servers: int = 1
    shared: bool = False
    workers: int | None = None
    most_waiting: float = math.inf
    connections: tuple[str, int] | None = None


@dataclass
class Autoscaler:
    """Watches the busy share of a group and launches or stops machines."""

    group: str
    least: int
    most: int
    target: float
    period: float
    delay: float
    readings_out: int
    readings_in: int
    ready_after: float
    scale_in_under: float = 0.9


@dataclass
class Bucket:
    """A token bucket: ``rate`` a second, at most ``size`` saved."""

    rate: float
    size: float


@dataclass
class System:
    """One system and the requests it gets."""

    groups: dict[str, Machines]
    route: list[tuple[float, list[Work | Pause]]]
    """Kinds of request: their share, and their steps."""
    rate: Callable[[float], float]
    most_rate: float
    until: float
    skip: float = 0.0
    front: str | None = None
    """The group whose workers a request holds."""
    quota: Bucket | None = None
    patience: float = math.inf
    """An answer that takes longer counts as failed."""
    leaves: bool = False
    """Whether a request still waiting for a server then is dropped, or served for nothing."""
    retries: int = 0
    autoscaler: Autoscaler | None = None
    seed: int = 1


@dataclass
class Report:
    """What was counted after ``skip``."""

    times: list[float] = field(default_factory=list)
    started: list[float] = field(default_factory=list)
    kinds: list[int] = field(default_factory=list)
    offered: int = 0
    failed: int = 0
    refused: int = 0
    busy: dict[str, float] = field(default_factory=dict)
    launches: list[tuple[float, int]] = field(default_factory=list)
    seconds: float = 0.0

    def quantile(self, q: float, kind: int | None = None) -> float:
        times = sorted(
            t for t, k in zip(self.times, self.kinds, strict=True) if kind is None or k == kind
        )
        return times[min(len(times) - 1, int(q * len(times)))]

    @property
    def mean(self) -> float:
        return sum(self.times) / len(self.times)

    @property
    def throughput(self) -> float:
        return len(self.times) / self.seconds


class _Machine:
    """One machine: a queue in order, or processor sharing in virtual time."""

    def __init__(self, kind: Machines) -> None:
        self.kind = kind
        self.free = kind.servers
        self.queue: deque[tuple[_Request, float]] = deque()
        self.jobs: list[tuple[float, int, _Request]] = []
        self.virtual = 0.0
        self.since = 0.0
        self.launched = 0.0
        self.version = 0
        self.inside = 0
        self.door: deque[_Request] = deque()
        self.busy = 0.0
        self.spent = 0.0
        self.on = True
        self.running = 0
        self.connected = 0
        self.asking: deque[Callable[[], None]] = deque()

    def pace(self) -> float:
        n = len(self.jobs)
        return min(1.0, self.kind.servers / n) if n else 0.0


@dataclass(eq=False)
class _Request:
    born: float
    kind: int
    steps: list[Work | Pause]
    at: int = 0
    machine: _Machine | None = None
    connected: bool = False
    tries: int = 0
    measured: bool = False


class _Player:
    def __init__(self, system: System) -> None:
        self.system = system
        self.random = random.Random(system.seed)
        self.events: list[tuple[float, int, Callable[[], None]]] = []
        self.order = itertools.count()
        self.now = 0.0
        self.machines = {g: [_Machine(k) for _ in range(k.count)] for g, k in system.groups.items()}
        self.report = Report()
        self.tokens = system.quota.size if system.quota else 0.0
        self.refilled = 0.0
        self.reading = [0, 0]
        self.spent_before = 0.0
        self.starting = 0

    def at(self, when: float, what: Callable[[], None]) -> None:
        heapq.heappush(self.events, (when, next(self.order), what))

    def draw(self, mean: float, cv: float) -> float:
        if mean <= 0 or cv <= 0:
            return mean
        if cv == 1.0:
            return self.random.expovariate(1 / mean)
        shape = 1 / (cv * cv)
        return self.random.gammavariate(shape, mean / shape)

    def play(self) -> Report:
        self.at(self.gap(), self.arrive)
        if self.system.autoscaler is not None:
            self.at(self.system.autoscaler.period, self.read_metric)
        while self.events and self.events[0][0] <= self.system.until:
            self.now, _, what = heapq.heappop(self.events)
            what()
        self.now = self.system.until
        for name, machines in self.machines.items():
            for m in machines:
                self.touch(m)
            self.report.busy[name] = sum(m.busy for m in machines)
        self.report.seconds = self.system.until - self.system.skip
        return self.report

    # Arrivals

    def gap(self) -> float:
        t = self.now
        while True:
            t += self.random.expovariate(self.system.most_rate)
            if self.random.random() * self.system.most_rate <= self.system.rate(t):
                return t
            if t > self.system.until:
                return t

    def arrive(self) -> None:
        self.at(self.gap(), self.arrive)
        pick, kind = self.random.random(), 0
        for kind, (share, _) in enumerate(self.system.route):  # noqa: B007
            pick -= share
            if pick < 0:
                break
        request = _Request(self.now, kind, self.system.route[kind][1])
        request.measured = self.now >= self.system.skip
        if request.measured:
            self.report.offered += 1
        self.enter(request)

    def enter(self, request: _Request) -> None:
        quota = self.system.quota
        if quota is not None:
            gained = (self.now - self.refilled) * quota.rate
            self.tokens, self.refilled = min(quota.size, self.tokens + gained), self.now
            if self.tokens < 1:
                self.fail(request)
                return
            self.tokens -= 1
        front = self.system.front
        if front is None:
            self.go_on(request)
            return
        machine = self.random.choice([m for m in self.machines[front] if m.on])
        request.machine = machine
        limit = machine.kind.workers or math.inf
        if machine.inside < limit:
            machine.inside += 1
            self.go_on(request)
        elif len(machine.door) >= machine.kind.most_waiting:
            request.machine = None
            self.fail(request)
        else:
            machine.door.append(request)

    def fail(self, request: _Request) -> None:
        if request.measured:
            self.report.refused += 1
        if request.tries < self.system.retries:
            again = _Request(
                request.born,
                request.kind,
                request.steps,
                tries=request.tries + 1,
                measured=request.measured,
            )
            self.at(self.now + self.random.uniform(0, 2), lambda: self.enter(again))
        elif request.measured:
            self.report.failed += 1

    # Steps

    def go_on(self, request: _Request) -> None:
        if request.connected and request.machine is not None:
            request.connected = False
            if request.machine.asking:
                request.machine.asking.popleft()()
            else:
                request.machine.connected -= 1
        if request.at >= len(request.steps):
            self.leave(request)
            return
        step = request.steps[request.at]
        request.at += 1
        if isinstance(step, Pause):
            self.at(self.now + self.draw(step.mean, step.cv), lambda: self.go_on(request))
            return
        if self.system.front == step.group and request.machine is not None:
            machine = request.machine
        else:
            machine = self.random.choice([m for m in self.machines[step.group] if m.on])
            pool = request.machine.kind.connections if request.machine is not None else None
            if pool is not None and pool[0] == step.group and request.machine is not None:
                request.connected = True
                if request.machine.connected >= pool[1]:
                    request.machine.asking.append(lambda: self.work(machine, request, step))
                    return
                request.machine.connected += 1
        self.work(machine, request, step)

    def work(self, machine: _Machine, request: _Request, step: Work) -> None:
        size = self.draw(step.mean, step.cv)
        if machine.kind.shared:
            self.touch(machine)
            heapq.heappush(machine.jobs, (machine.virtual + size, next(self.order), request))
            self.plan(machine)
        elif machine.free > 0:
            self.serve(machine, request, size)
        elif len(machine.queue) >= machine.kind.most_waiting:
            self.fail(request)
        else:
            machine.queue.append((request, size))

    def serve(self, machine: _Machine, request: _Request, size: float) -> None:
        self.touch(machine)
        machine.free -= 1
        machine.running += 1

        def done() -> None:
            self.touch(machine)
            machine.free += 1
            machine.running -= 1
            while machine.queue:
                following, needed = machine.queue.popleft()
                late = self.now - following.born > self.system.patience
                if not (self.system.leaves and late):
                    self.serve(machine, following, needed)
                    break
                self.fail(following)
            self.go_on(request)

        self.at(self.now + size, done)

    def touch(self, machine: _Machine) -> None:
        """Bring a machine's virtual time and busy time up to now."""
        passed = self.now - machine.since
        if passed <= 0:
            return
        if machine.kind.shared:
            machine.virtual += passed * machine.pace()
            busy = min(len(machine.jobs), machine.kind.servers)
        else:
            busy = machine.running
        counted = (
            passed if machine.since >= self.system.skip else max(0.0, self.now - self.system.skip)
        )
        machine.busy += busy * min(passed, counted)
        machine.spent += busy * passed
        machine.since = self.now

    def plan(self, machine: _Machine) -> None:
        machine.version += 1
        version = machine.version
        if not machine.jobs:
            return
        wait = max(0.0, machine.jobs[0][0] - machine.virtual) / machine.pace()

        def done() -> None:
            if version != machine.version:
                return
            self.touch(machine)
            _, _, request = heapq.heappop(machine.jobs)
            self.plan(machine)
            self.go_on(request)

        self.at(self.now + wait, done)

    def leave(self, request: _Request) -> None:
        machine = request.machine
        if machine is not None:
            machine.inside -= 1
            if machine.door:
                following = machine.door.popleft()
                machine.inside += 1
                self.go_on(following)
        took = self.now - request.born
        if not request.measured:
            return
        if took > self.system.patience:
            self.report.failed += 1
            return
        self.report.times.append(took)
        self.report.started.append(request.born)
        self.report.kinds.append(request.kind)

    # Scaling

    def read_metric(self) -> None:
        rule = self.system.autoscaler
        assert rule is not None
        self.at(self.now + rule.period, self.read_metric)
        machines = [m for m in self.machines[rule.group] if m.on]
        for m in machines:
            self.touch(m)
        spent = sum(m.spent for m in machines)
        capacity = sum(m.kind.servers * min(rule.period, self.now - m.launched) for m in machines)
        share = (spent - self.spent_before) / max(capacity, 1e-9)
        self.spent_before = spent
        self.at(self.now + rule.delay, lambda: self.decide(share))

    def decide(self, share: float) -> None:
        rule = self.system.autoscaler
        assert rule is not None
        # A machine that joins at this very moment is not seen yet. Which of the two events came
        # first used to depend on the delay of the metric, as both were due at the same time.
        there = [m for m in self.machines[rule.group] if m.on]
        machines = [m for m in there if m.launched < self.now or m.launched <= 0]
        self.reading[0] = self.reading[0] + 1 if share > rule.target else 0
        self.reading[1] = self.reading[1] + 1 if share < rule.target * rule.scale_in_under else 0
        wanted = min(rule.most, max(rule.least, math.ceil(len(machines) * share / rule.target)))
        if self.reading[0] >= rule.readings_out and wanted > len(there) + self.starting:
            for _ in range(wanted - len(there) - self.starting):
                self.starting += 1
                self.at(self.now + rule.ready_after, self.launch)
            # The count of high readings goes on: "the alarm continues to invoke the action once per
            # minute that the alarm remains in the new state" (CloudWatch user guide,
            # docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/AlarmThatSendsEmail.html).
            self.report.launches.append((self.now, wanted))

    def launch(self) -> None:
        rule = self.system.autoscaler
        assert rule is not None
        self.starting -= 1
        machine = _Machine(self.system.groups[rule.group])
        machine.since = machine.launched = self.now
        self.machines[rule.group].append(machine)


def play(system: System) -> Report:
    """Play the system and return what happened."""
    return _Player(system).play()
