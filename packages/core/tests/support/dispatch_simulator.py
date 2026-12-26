"""Plays requests one by one through a balancer and the instances of one group.

It is a referee for the load model and shares nothing with it: no import, no formula. Whatever it
reports is counted. A balancer picks an instance for every request (or for every client, when
clients stay), an instance works on its requests with its CPUs, and instances join, die and leave
at given times.
"""

from __future__ import annotations

import heapq
import math
import random
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

PERIOD = 0.1
"""Seconds of the kernel's CPU accounting, for a container with a limit."""


@dataclass(frozen=True)
class Joins:
    """Instances that start to get requests at a moment."""

    at: float
    count: int
    zone: int = 0


@dataclass(frozen=True)
class Dies:
    """Instances that are gone from one moment to another; the balancer notices later."""

    at: float
    until: float
    first: int
    count: int
    noticed: float


@dataclass(frozen=True)
class Leaves:
    """Instances that get nothing new; what they still have after ``drain`` seconds fails."""

    at: float
    count: int
    drain: float


@dataclass(frozen=True)
class Fleet:
    """A group of instances and who hands out requests to them.

    Attributes:
        zones: Instances in each zone.
        cpus: CPUs of one.
        limit: The CPU limit of a container; ``cpus`` are then those of its machine.
        shared: Whether requests share the CPUs; else they are served in order.
        places: Requests one takes at once; None for any number.
        work: CPU seconds of a request.
        varies: Standard deviation of that over the average.
        pause: Seconds a request waits for something else while it has its place.
        algorithm: ``random``, ``round_robin``, ``least``, ``two`` (different ones),
            ``draws`` (two that may be the same) or ``hash``.
        balancers: Nodes that hand out requests.
        cross_zone: Whether each node knows the instances of all zones.
        session: Seconds a client stays, when it stays with one instance.
        clients: Clients there are at once then.
        slow_start: Seconds until a new instance gets its full share.
        events: What happens on the way.
    """

    zones: tuple[int, ...] = (4,)
    cpus: int = 2
    limit: float = 0.0
    shared: bool = True
    places: int | None = None
    work: float = 0.05
    varies: float = 1.0
    pause: float = 0.0
    algorithm: str = "random"
    balancers: int = 1
    cross_zone: bool = True
    session: float = 0.0
    clients: int = 0
    slow_start: float = 0.0
    events: tuple[Joins | Dies | Leaves, ...] = ()

    @property
    def capacity(self) -> float:
        """Requests a second that all instances together finish at most."""
        return sum(self.zones) * (self.limit or self.cpus) / self.work


@dataclass(eq=False)
class _Request:
    came: float
    work: float
    balancer: int = 0
    done: bool = False
    failed: bool = False
    ends: float = math.inf


@dataclass(eq=False)
class _Instance:
    """One instance: its places, its CPUs and what is on them.

    The CPUs share time evenly, so all requests on them advance alike: ``clock`` is how much work
    each has got since the start, and a request ends when it has reached its own mark.
    """

    zone: int
    since: float
    counts: list[int]
    place: int = 0
    held: int = 0
    line: deque[_Request] = field(default_factory=deque)
    running: list[tuple[float, int, _Request]] = field(default_factory=list)
    ready: deque[_Request] = field(default_factory=deque)
    clock: float = 0.0
    seen: float = 0.0
    turn: int = 0
    used: float = 0.0
    period: int = 0
    paused: bool = False
    dead: bool = False
    known: bool = True
    leaving: bool = False
    inside: set[_Request] = field(default_factory=set)


@dataclass
class Played:
    """What was counted.

    Attributes:
        times: Response times of the answered requests in the order they came, with that moment.
        failed: When the failed ones came.
        sent: The instance that each request was given to, by its place, with the moment.
    """

    times: list[tuple[float, float]]
    failed: list[float]
    sent: list[tuple[float, int]]

    def share(self, places: set[int], start: float, end: float) -> float:
        """Return the share of the requests of some time that went to some instances."""
        there = [place in places for at, place in self.sent if start <= at < end]
        return sum(there) / max(len(there), 1)

    def between(self, start: float, end: float) -> list[float]:
        """Return the response times of those that came in some time, sorted."""
        return sorted(t for at, t in self.times if start <= at < end)

    def errors(self, start: float, end: float) -> float:
        """Return the share of those that came in some time and failed."""
        lost = sum(1 for at in self.failed if start <= at < end)
        fine = sum(1 for at, _ in self.times if start <= at < end)
        return lost / max(lost + fine, 1)


def share_of(times: list[float], level: float) -> float:
    """Return the time that a share of some sorted ones stays under."""
    return times[min(int(level * len(times)), len(times) - 1)]


class _Play:
    def __init__(self, fleet: Fleet, rate: Callable[[float], float], most: float, seed: int):
        self.fleet = fleet
        self.rate, self.most = rate, most
        self.random = random.Random(seed)
        self.now = 0.0
        self.events: list[tuple[float, int, Callable[[], None]]] = []
        self.number = 0
        self.times: list[tuple[float, float]] = []
        self.failed: list[float] = []
        self.sent: list[tuple[float, int]] = []
        self.instances = [
            _Instance(z, -math.inf, [0] * fleet.balancers)
            for z, count in enumerate(fleet.zones)
            for _ in range(count)
        ]
        for place, instance in enumerate(self.instances):
            instance.place = place
        self.next = [self.random.randrange(1 << 20) for _ in range(fleet.balancers)]
        self.homes: list[_Instance | None] = [None] * fleet.clients

    def at(self, when: float, what: Callable[[], None]) -> None:
        self.number += 1
        heapq.heappush(self.events, (when, self.number, what))

    def draw(self, mean: float, varies: float) -> float:
        if varies == 1:
            return self.random.expovariate(1 / mean)
        if varies <= 0:
            return mean
        return self.random.gammavariate(1 / varies**2, mean * varies**2)

    # The balancer ------------------------------------------------------------------------------

    def pick(self, balancer: int) -> _Instance:
        fleet, dice = self.fleet, self.random
        there = [i for i in self.instances if i.known and not i.leaving]
        if not fleet.cross_zone:
            zones = sorted({i.zone for i in there})
            zone = zones[balancer % len(zones)]
            there = [i for i in there if i.zone == zone]
        if fleet.slow_start > 0:
            shares = [min(max(self.now - i.since, 1.0) / fleet.slow_start, 1.0) for i in there]
            if min(shares) < 1:
                return dice.choices(there, shares)[0]
        if fleet.algorithm == "round_robin":
            self.next[balancer] += 1
            return there[self.next[balancer] % len(there)]
        if fleet.algorithm == "least":
            fewest = min(i.counts[balancer] for i in there)
            return dice.choice([i for i in there if i.counts[balancer] == fewest])
        if fleet.algorithm == "two" and len(there) > 1:
            one, other = dice.sample(there, 2)
            return one if one.counts[balancer] <= other.counts[balancer] else other
        if fleet.algorithm == "draws":
            one, other = dice.choices(there, k=2)
            return one if one.counts[balancer] <= other.counts[balancer] else other
        return dice.choice(there)

    def arrive(self) -> None:
        self.at(self.now + self.random.expovariate(self.most), self.arrive)
        if self.random.random() * self.most > self.rate(self.now):
            return
        fleet = self.fleet
        balancer = self.random.randrange(fleet.balancers)
        if fleet.clients:
            client = self.random.randrange(fleet.clients)
            home = self.homes[client]
            if home is None or home.leaving or not home.known:
                home = self.homes[client] = self.pick(balancer)
        else:
            home = self.pick(balancer)
        request = _Request(self.now, self.draw(fleet.work, fleet.varies), balancer)
        self.sent.append((self.now, home.place))
        if home.dead:
            self.failed.append(self.now)
            return
        home.counts[balancer] += 1
        home.inside.add(request)
        if fleet.places is not None and home.held >= fleet.places:
            home.line.append(request)
        else:
            self.enter(home, request)

    def change_client(self) -> None:
        """Let one client go and another come in its place."""
        self.at(self.now + self.random.expovariate(self.fleet.clients / self.fleet.session),
                self.change_client)  # fmt: skip
        self.homes[self.random.randrange(self.fleet.clients)] = None

    # An instance -------------------------------------------------------------------------------

    def enter(self, home: _Instance, request: _Request) -> None:
        home.held += 1
        if self.fleet.pause > 0:
            self.at(self.now + self.draw(self.fleet.pause, 0.5), lambda: self.on_cpu(home, request))
        else:
            self.on_cpu(home, request)

    def on_cpu(self, home: _Instance, request: _Request) -> None:
        if request.failed:
            return
        self.advance(home)
        if not self.fleet.shared and len(home.running) >= self.fleet.cpus:
            home.ready.append(request)
            return
        self.number += 1
        heapq.heappush(home.running, (home.clock + request.work, self.number, request))
        self.plan(home)

    def speed(self, home: _Instance) -> float:
        """Return how fast the requests on the CPUs advance."""
        if home.paused or not home.running:
            return 0.0
        return min(1.0, self.fleet.cpus / len(home.running))

    def advance(self, home: _Instance) -> None:
        passed = self.now - home.seen
        speed = self.speed(home)
        home.clock += passed * speed
        home.used += passed * speed * len(home.running)
        home.seen = self.now
        if self.fleet.limit:
            period = int(self.now / PERIOD + 1e-9)
            if period > home.period:
                home.period, home.used, home.paused = period, 0.0, False

    def plan(self, home: _Instance) -> None:
        """Set the next moment at which something happens on the CPUs."""
        home.turn += 1
        turn = home.turn
        speed = self.speed(home)
        when = math.inf
        if speed > 0:
            when = self.now + max(home.running[0][0] - home.clock, 0.0) / speed
        if self.fleet.limit and home.running:
            when = min(when, (home.period + 1) * PERIOD)
            if speed > 0:
                left = max(self.fleet.limit * PERIOD - home.used, 0.0)
                when = min(when, self.now + left / (speed * len(home.running)))
        if when < math.inf:
            self.at(when, lambda: self.tick(home, turn))

    def tick(self, home: _Instance, turn: int) -> None:
        if turn != home.turn or home.dead:
            return
        self.advance(home)
        while home.running and home.running[0][0] <= home.clock + 1e-12:
            _, _, request = heapq.heappop(home.running)
            if home.ready:
                following = home.ready.popleft()
                self.number += 1
                heapq.heappush(home.running, (home.clock + following.work, self.number, following))
            self.finish(home, request)
        if self.fleet.limit and home.used >= self.fleet.limit * PERIOD - 1e-9:
            home.paused = True
        self.plan(home)

    def finish(self, home: _Instance, request: _Request) -> None:
        if request.failed:
            return
        request.done = True
        self.times.append((request.came, self.now - request.came))
        home.counts[request.balancer] -= 1
        home.inside.discard(request)
        home.held -= 1
        if home.line:
            self.enter(home, home.line.popleft())

    # What happens to instances -----------------------------------------------------------------

    def fail_all(self, home: _Instance) -> None:
        for request in home.inside:
            request.failed = True
            self.failed.append(request.came)
        home.inside.clear()
        home.line.clear()
        home.running.clear()
        home.ready.clear()
        home.counts = [0] * self.fleet.balancers
        home.held = 0
        home.turn += 1

    def happen(self, event: Joins | Dies | Leaves) -> None:
        if isinstance(event, Joins):
            self.instances += [
                _Instance(event.zone, self.now, [0] * self.fleet.balancers, seen=self.now,
                          period=int(self.now / PERIOD))
                for _ in range(event.count)
            ]  # fmt: skip
            for place, instance in enumerate(self.instances):
                instance.place = place
            return
        if isinstance(event, Dies):
            gone = self.instances[event.first : event.first + event.count]
            for home in gone:
                self.fail_all(home)
                home.dead = True

            def notice() -> None:
                for home in gone:
                    home.known = False

            def back() -> None:
                for home in gone:
                    home.dead, home.known, home.seen = False, True, self.now

            self.at(self.now + event.noticed, notice)
            self.at(event.until, back)
            return
        leaving = [i for i in self.instances if not i.leaving][-event.count :]
        for home in leaving:
            home.leaving = True

        def cut() -> None:
            for home in leaving:
                self.fail_all(home)

        self.at(self.now + event.drain, cut)


def play(
    fleet: Fleet,
    rate: float | Callable[[float], float],
    seconds: float,
    seed: int,
    most: float | None = None,
) -> Played:
    """Play ``seconds`` of requests.

    Args:
        fleet: The group.
        rate: Requests a second, or how many at each moment.
        seconds: How long.
        seed: What the dice start with.
        most: The highest rate there is, when it changes.
    """
    given = (lambda _: rate) if not callable(rate) else rate
    top = most if most is not None else given(0.0)
    game = _Play(fleet, given, top, seed)
    game.at(0.0, game.arrive)
    if fleet.clients and fleet.session > 0:
        game.at(0.0, game.change_client)
    for event in fleet.events:
        game.at(event.at, lambda event=event: game.happen(event))
    events = game.events
    while events and events[0][0] <= seconds:
        game.now, _, what = heapq.heappop(events)
        what()
    return Played(game.times, game.failed, game.sent)


def spread(values: list[float]) -> tuple[float, float]:
    """Return the average and the 95th percentile of sorted times."""
    return sum(values) / len(values), share_of(values, 0.95)


__all__ = ["Dies", "Fleet", "Joins", "Leaves", "Played", "play", "share_of", "spread"]
