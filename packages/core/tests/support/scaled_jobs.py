"""KEDA's ScaledJob message by message, written from ``pkg/scaling/executor/scale_jobs.go``."""

from __future__ import annotations

import heapq
import math
import random
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

__all__ = ["Found", "ScaledJob", "average"]


@dataclass
class Found:
    """Averages of one run.

    Attributes:
        pods: Pods there on average, those that start included.
        messages: Messages waiting or worked on, on average.
        most: The most pods at one time.
    """

    pods: float
    messages: float
    most: int


@dataclass
class ScaledJob:
    """The operator, its Jobs and a queue.

    A Job that finds no message ends, but for as many as ``least``: those wait for one.
    """

    strategy: str = "default"
    target: float = 1.0
    least: int = 0
    most: int = 100
    poll: float = 30.0
    counts_taken: bool = True
    deduction: int = 0
    share: float = 1.0
    start_s: float = 20.0
    work_s: float = 60.0
    rng: random.Random = field(default_factory=lambda: random.Random(1))

    def starts(self, messages: int, running: int, pending: int) -> int:
        """Return the Jobs of one look: ``getScalingDecision`` and ``createJobs``."""
        if running < self.least:
            return self.least - running
        running -= self.least
        most = self.most - self.least
        wanted = min(math.ceil(messages / self.target), most)
        to = messages
        if self.strategy == "accurate":
            over = wanted + running - pending > most
            allowed = most - running if over else wanted - pending
        elif self.strategy == "custom":
            allowed = min(wanted - self.deduction - int(running * self.share), most)
        elif self.strategy == "eager":
            allowed, to = min(most - running - pending, wanted), most
        else:
            allowed = wanted - running
        return max(min(to, allowed), 0) if messages > 0 or self.least > 0 else 0

    def run(self, rate: Callable[[float], float], peak: float, lasts: float) -> Found:
        """Play ``lasts`` seconds; each Job takes ``target`` messages one after the other."""
        events: list[tuple[float, int, str, int]] = []
        number = 0

        def add(at: float, what: str, job: int = 0) -> None:
            nonlocal number
            number += 1
            heapq.heappush(events, (at, number, what, job))

        waiting: deque[float] = deque()
        taken: dict[int, int] = {}
        idle: deque[int] = deque()
        pending = running = done = most = 0
        pod_seconds = message_seconds = last = 0.0
        add(self.rng.expovariate(peak), "message")
        add(self.poll, "look")
        while events and events[0][0] <= lasts:
            now, _, what, job = heapq.heappop(events)
            pod_seconds += (pending + running) * (now - last)
            message_seconds += (len(waiting) + sum(taken.values())) * (now - last)
            last = now
            if what == "message":
                if self.rng.random() < rate(now) / peak:
                    waiting.append(now)
                    if idle:
                        taken[idle[0]] = 1
                        waiting.popleft()
                        add(now + self.rng.expovariate(1 / self.work_s), "ends", idle.popleft())
                add(now + self.rng.expovariate(peak), "message")
            elif what == "look":
                messages = len(waiting) + (sum(taken.values()) if self.counts_taken else 0)
                for _ in range(self.starts(messages, pending + running, pending)):
                    done += 1
                    pending += 1
                    add(now + self.start_s, "begins", done)
                add(now + self.poll, "look")
            elif what == "begins":
                pending -= 1
                got = min(len(waiting), max(int(self.target), 1))
                for _ in range(got):
                    waiting.popleft()
                if got:
                    running += 1
                    taken[job] = got
                    add(now + self.rng.expovariate(1 / self.work_s), "ends", job)
                elif len(idle) < self.least:
                    running += 1
                    idle.append(job)
            else:
                taken[job] -= 1
                if taken[job]:
                    add(now + self.rng.expovariate(1 / self.work_s), "ends", job)
                else:
                    del taken[job]
                    running -= 1
            most = max(most, pending + running)
        return Found(pod_seconds / last, message_seconds / last, most)


def average(job: ScaledJob, rate: float, lasts: float, runs: int = 6) -> Found:
    """Return the averages of several runs at one rate."""
    found = []
    for seed in range(runs):
        job.rng = random.Random(seed)
        found.append(job.run(lambda _: rate, rate, lasts))
    return Found(
        sum(f.pods for f in found) / runs,
        sum(f.messages for f in found) / runs,
        max(f.most for f in found),
    )
