"""A discrete-event simulator for the shapes systems take in real life.

:mod:`support.request_simulator` plays random queues. This one plays what people build out of
them: caches that expire and fill again, queues that hand a message out twice, pods that are
paused by their CPU limit, functions that start cold, calls that go out side by side, clients
that back off. A request is a small Python generator that says what it does next, so a shape
reads like the program it stands for.

It is a referee for the load model and shares nothing with it: no import, no formula. All it
reports is counted.
"""

from __future__ import annotations

import heapq
import itertools
import math
import random
from bisect import bisect_left
from collections import OrderedDict, deque
from collections.abc import Callable, Generator, Iterable
from dataclasses import dataclass, field

type Resume = Callable[[object], None]
type Wish = Callable[[Resume], None]
"""What a request asks for; it is called with what to do once it is granted."""
type Program = Generator[Wish, object, object]


class World:
    """The clock, the dice and what is counted."""

    def __init__(self, seed: int) -> None:
        self.now = 0.0
        self.random = random.Random(seed)
        self._events: list[tuple[float, int, Callable[[], None]]] = []
        self._order = itertools.count()

    def at(self, when: float, what: Callable[[], None]) -> None:
        heapq.heappush(self._events, (when, next(self._order), what))

    def run(self, until: float) -> None:
        events = self._events
        while events and events[0][0] <= until:
            self.now, _, what = heapq.heappop(events)
            what()
        self.now = until

    def draw(self, mean: float, cv: float) -> float:
        """Draw a gamma time."""
        if mean <= 0 or cv <= 0:
            return max(mean, 0.0)
        if cv == 1.0:
            return self.random.expovariate(1 / mean)
        shape = 1 / (cv * cv)
        return self.random.gammavariate(shape, mean / shape)

    def start(self, program: Program, done: Resume | None = None) -> None:
        """Run a program from one wish to the next."""

        def go_on(value: object) -> None:
            try:
                wish = program.send(value)
            except StopIteration as end:
                if done is not None:
                    done(end.value)
                return
            wish(go_on)

        go_on(None)

    def sleep(self, seconds: float) -> Wish:
        return lambda resume: self.at(self.now + seconds, lambda: resume(None))

    def side_by_side(self, programs: Iterable[Program]) -> Wish:
        """Run several programs at once and go on when the slowest has ended."""
        every = list(programs)

        def wish(resume: Resume) -> None:
            left = [len(every)]

            def one(_value: object) -> None:
                left[0] -= 1
                if not left[0]:
                    resume(None)

            for program in every:
                self.start(program, one)

        return wish

    def arrivals(self, rate: Callable[[float], float], most: float, until: float,
                 each: Callable[[], None]) -> None:  # fmt: skip
        """Call ``each`` at random moments, ``rate`` times a second."""

        def following() -> None:
            t = self.now
            while t <= until:
                t += self.random.expovariate(most)
                if self.random.random() * most <= rate(t):
                    self.at(t, arrive)
                    return

        def arrive() -> None:
            following()
            each()

        following()


class Places:
    """Workers, connections or servers taken one by one, in order of asking."""

    def __init__(self, world: World, count: float, most_waiting: float = math.inf) -> None:
        self.world, self.count, self.most_waiting = world, count, most_waiting
        self.taken = 0
        self.line: deque[Resume] = deque()
        self._since = self._busy = 0.0

    def _note(self) -> None:
        self._busy += self.taken * (self.world.now - self._since)
        self._since = self.world.now

    def ask(self) -> Wish:
        """Wait for a place; the answer is False when too many wait already."""

        def wish(resume: Resume) -> None:
            if self.taken < self.count:
                self._note()
                self.taken += 1
                resume(True)
            elif len(self.line) >= self.most_waiting:
                resume(False)
            else:
                self.line.append(resume)

        return wish

    def leave(self) -> None:
        if self.line and self.taken <= self.count:
            self.line.popleft()(True)
        else:
            self._note()
            self.taken -= 1

    def add(self, more: int) -> None:
        self.count += more
        while self.line and self.taken < self.count:
            self._note()
            self.taken += 1
            self.line.popleft()(True)

    def busy(self) -> float:
        """Place-seconds taken so far."""
        self._note()
        return self._busy


class Cpu:
    """CPUs shared by the work on them.

    With ``quota`` it is a container with a CPU limit as Linux enforces it: work runs at full
    speed until the CPU seconds of a period are used up and stands still until the next one.
    """

    def __init__(
        self, world: World, cores: float, quota: float | None = None, period: float = 0.1
    ) -> None:
        self.world, self.cores, self.quota, self.period = world, cores, quota, period
        self.jobs: list[tuple[float, int, Resume]] = []
        self._order = itertools.count()
        self.virtual = self._since = 0.0
        self.spent = 0.0
        self._plan = 0
        self._left = quota if quota is not None else math.inf
        self._round = 0

    def _touch(self) -> None:
        now = self.world.now
        passed, self._since = now - self._since, now
        if passed > 0 and self.jobs and self._left > 0:
            n = len(self.jobs)
            used = min(n, self.cores) * passed
            self.virtual += used / n
            self.spent += used
            self._left -= used
            if self._left < 1e-9:
                self._left = 0.0
        if self.quota is not None:
            here = int(now / self.period + 1e-9)
            if here > self._round:
                self._round, self._left = here, self.quota

    def spent_now(self) -> float:
        """CPU seconds used so far."""
        self._touch()
        self._next()
        return self.spent

    def work(self, seconds: float) -> Wish:
        def wish(resume: Resume) -> None:
            self._touch()
            heapq.heappush(self.jobs, (self.virtual + seconds, next(self._order), resume))
            self._next()

        return wish

    def _next(self) -> None:
        self._plan += 1
        plan = self._plan
        if not self.jobs:
            return
        now, n = self.world.now, len(self.jobs)
        if self._left <= 0:
            when = (self._round + 1) * self.period
        else:
            pace = min(n, self.cores)
            when = now + max(0.0, self.jobs[0][0] - self.virtual) * n / pace
            if self.quota is not None:
                when = min(when, now + self._left / pace, (self._round + 1) * self.period)

        def check() -> None:
            if plan != self._plan:
                return
            self._touch()
            ended: list[Resume] = []
            while self.jobs and self.jobs[0][0] <= self.virtual + 1e-9:
                ended.append(heapq.heappop(self.jobs)[2])
            self._next()
            for resume in ended:
                resume(None)

        self.world.at(max(when, now), check)


class Cache:
    """A cache of single keys that fills on a miss, forgets the oldest and lets keys expire."""

    def __init__(self, world: World, keys: int, skew: float, room: int, lives: float) -> None:
        self.world, self.room, self.lives = world, room, lives
        total, sums = 0.0, []
        for k in range(1, keys + 1):
            total += k**-skew
            sums.append(total)
        self._sums, self._total = sums, total
        self._held: OrderedDict[int, float] = OrderedDict()
        self.asked = self.missed = 0

    def key(self) -> int:
        """Pick a key; a few are asked for far more often than the rest."""
        return bisect_left(self._sums, self.world.random.random() * self._total)

    def get(self, key: int) -> bool:
        self.asked += 1
        ends = self._held.get(key)
        if ends is None or ends < self.world.now:
            self.missed += 1
            return False
        self._held.move_to_end(key)
        return True

    def put(self, key: int) -> None:
        # Not all at the same moment, as people set it to avoid just that.
        self._held[key] = self.world.now + self.lives * self.world.random.uniform(0.8, 1.2)
        self._held.move_to_end(key)
        if len(self._held) > self.room:
            self._held.popitem(last=False)

    def flush(self) -> None:
        self._held.clear()


@dataclass
class Counted:
    """What happened to the requests that came after the warm-up."""

    begun: float
    times: list[float] = field(default_factory=list)
    started: list[float] = field(default_factory=list)
    kinds: list[int] = field(default_factory=list)
    offered: int = 0
    failed: int = 0
    attempts: int = 0
    done: int = 0
    """Requests that ended in the time counted, whenever they came."""
    use: dict[str, float] = field(default_factory=dict)
    """Share of each limit that was taken over the time counted."""
    seconds: float = 0.0
    series: dict[str, list[tuple[float, float]]] = field(default_factory=dict)

    def quantile(self, level: float, kind: int | None = None) -> float:
        times = sorted(
            t for t, k in zip(self.times, self.kinds, strict=True) if kind is None or k == kind
        )
        return times[min(len(times) - 1, int(level * len(times)))]

    @property
    def mean(self) -> float:
        return sum(self.times) / len(self.times)

    @property
    def throughput(self) -> float:
        return self.done / self.seconds

    def answered(self, born: float, now: float, kind: int = 0) -> None:
        self.done += now >= self.begun
        if born >= self.begun:
            self.times.append(now - born)
            self.started.append(born)
            self.kinds.append(kind)
