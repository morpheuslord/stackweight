"""Jobs that are started for messages: KEDA's ScaledJob.

No pod is kept or taken away. Once per ``poll`` the operator counts the messages and starts a Job
for each one, or for so many of them. A Job takes its messages when its container runs, works on
them and ends. So every message pays for a start, and how many Jobs run follows from how long the
work takes. The strategies are those of ``pkg/scaling/executor/scale_jobs.go`` in
https://github.com/kedacore/keda, read on 26 December 2026.

The simulation follows averages: 0.3 messages are three times in ten one message, for which three
times in ten one Job starts.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

from stackweight.timeline.queueing import erlang_b
from stackweight.timeline.scaler import Scaler, Watch
from stackweight.timeline.scaling import Jobs
from stackweight.timeline.stands import Change, Stand

__all__ = ["JobStarter", "batches"]

_SMALL = 1e-9
_MANY = 50.0
"""Messages from which on chance no longer changes how many Jobs they need."""


def batches(messages: float, each: float) -> float:
    """Return how many Jobs start on average for messages that come by chance."""
    if messages <= 0:
        return 0.0
    if messages / each >= _MANY:
        return messages / each + (0.5 - 0.5 / each)
    found, below, chance, n = 0.0, 0.0, math.exp(-messages), 0
    if chance <= 0:  # hundreds of messages for a few Jobs
        return max(math.ceil(messages / each - _SMALL), 1.0)
    while below < 1 - 1e-9 and n <= messages + 20 * math.sqrt(messages) + 20:
        found += chance * math.ceil(n / each - _SMALL)
        below += chance
        n += 1
        chance *= messages / n
    return found


def _over(stock: float, mean: float) -> float:
    """Return how many of the messages that come by chance find none of ``stock`` Jobs left."""
    if mean <= 0 or mean > 200:
        return max(mean - stock, 0.0)
    chance, found = math.exp(-mean), mean - stock  # that of those over it, less those under it
    for n in range(math.ceil(stock)):
        found += chance * (stock - n)
        chance *= mean / (n + 1)
    return found


@dataclass(slots=True)
class JobStarter(Scaler):
    """The Jobs of one ScaledJob through time.

    Attributes:
        inside: Messages that its Jobs have taken and not finished.
        taken: Those they took in this step.
        serving: Jobs that work, on average over the step: one that begins half way counts half.
    """

    inside: float = 0.0
    taken: float = 0.0
    serving: float = 0.0
    _late: float = 0.0
    _idle: float = 0.0
    _starts: list[tuple[float, float, float]] = field(default_factory=list)
    _worked: float = 0.0
    _paid: float = 0.0
    _before: float = 0.0
    _seconds: float = 0.0
    _asks: float = 0.0
    _chance: float = 0.0
    _last: float = 0.0
    _messages: float = 0.0

    @property
    def _jobs(self) -> Jobs:
        jobs = self.rule.jobs
        return jobs if jobs is not None else Jobs()

    @property
    def watch(self) -> Watch:
        """The Jobs that the messages ask for."""
        rule = self.rule
        seen = self._messages / (rule.target or 1.0)
        return Watch(rule.min, rule.max, max(self._asks, self.wanted), "messages", seen)

    @property
    def stand(self) -> Stand:
        """The Jobs that work, and those whose container still starts, on average."""
        rule, placeless = self.rule, self._placeless
        starting = max(self._paid - self.serving - placeless, 0.0)
        return Stand(rule.min, rule.max, self.serving, starting, waiting=placeless)

    @property
    def paid(self) -> float:
        """Pods paid for, on average over the last step."""
        return self._paid

    def bill(self, now: float) -> tuple[float, float]:
        """Return what is paid for since the last call, as :meth:`Scaler.bill`."""
        del now
        seconds, self._seconds = self._seconds, 0.0
        return self._paid, seconds

    def arrive(self, now: float, step: float = 0.0) -> None:
        """Let the Jobs begin that are due in this step.

        They come at the same moment after every look, so one that is due late in a step would
        begin too soon or too late each time if it were moved to the start of one.
        """
        self._place(now, step)
        self._late = 0.0
        while self._launching and self._launching[0][0] < now + step - _SMALL:
            due, begun, count = self._launching.pop(0)
            self._starts.append((begun, due, count))
            self.ready += count
            self._late += count * max(due - now, 0.0) / step if step > 0 else 0.0

    def work(self, waiting: float, coming: float, seconds: float, step: float) -> float:
        """Give messages to the Jobs that have none and return how many messages they finish.

        A Job for which nothing is left ends, but for as many as the minimum, which wait.

        Args:
            waiting: Messages in the queue when the step begins.
            coming: Those that come during it.
            seconds: What one message takes.
            step: The length of the step.
        """
        each, old = self._jobs.each, self.inside
        held = (each + 1) / 2  # what a Job still has of them, on average over its time
        empty = max(self.ready - old / held, 0.0)
        taken = min(waiting, empty * each)
        free = min(empty - taken / each, self.rule.min) * each
        found = min(coming, free)
        self.taken = taken + found
        self.inside = old + self.taken
        # Those that begin late in the step find messages that have come by then, and the others
        # come one after the other.
        late = min(self._late / empty, 1.0) if empty > 0 else 0.0
        first, last = max(free - coming * late, 0.0), free - found
        self._idle = (first + last) / 2 * (1 - late) / each
        span = max(seconds, _SMALL) * held / step
        done = (
            old * -math.expm1(-1 / span)
            + taken * -math.expm1(-(1 - late) / span)
            + found * (1 + span * math.expm1(-1 / span))
        )
        self.inside -= done
        self.ready = self.inside / held + last / each
        self._worked = done * seconds
        self.serving = max(self._worked / step, _SMALL) if self.taken + old > 0 else self._idle
        self._chance = self._by_chance(waiting, coming / step, seconds)
        return done

    def _by_chance(self, waiting: float, rate: float, seconds: float) -> float:
        """Return the messages that wait only because they don't come evenly."""
        jobs, rule, poll = self._jobs, self.rule, self.rule.period
        if rate <= 0 or waiting > 2 * rate * (poll + self.ready_after) + self.rule.max:
            return 0.0  # more wait anyway, and there chance changes nothing
        begins = poll / 2 + self.ready_after
        # The most Jobs are servers, each taken from the look until its messages are done.
        places, takes = round(rule.max), begins + seconds * jobs.each
        busy = rate / jobs.each * takes
        found = 0.0
        if 0.5 * places < busy < 0.98 * places and places <= 2000:
            lost = erlang_b(places, busy)
            waits = lost / (1 - busy / places * (1 - lost))
            uneven = (1 + (seconds * jobs.each / takes) ** 2) / 2
            found = waits * busy / (places - busy) * uneven * jobs.each
        # The Jobs of the minimum wait for messages; some looks find them all taken by then.
        if rule.min > 0:
            stock, over = rule.min * jobs.each, 0.0
            for part in (1, 3, 5, 7):
                mean = rate * (self.ready_after + poll * part / 8)
                over += (_over(stock, mean) - max(mean - stock, 0.0)) / 4
            found += over
            self._idle += over / jobs.each
        return found

    @property
    def held(self) -> float:
        """Messages taken by Jobs, and those that chance keeps waiting."""
        return self.inside + self._chance

    def observe(
        self,
        now: float,
        step: float,
        metric: float | Sequence[float | None] | None,
        uneven: float | Sequence[float] = 0.0,
    ) -> None:
        """Look at the queue as often as the step has polls.

        Args:
            now: When the step ends.
            step: Its length.
            metric: The messages that no Job has taken.
            uneven: Not used.
        """
        del uneven
        value = metric[0] if isinstance(metric, Sequence) else metric
        after = value if value is not None else 0.0
        poll = max(self.rule.period, _SMALL)
        begin, before = now - step, self._before
        looks = math.floor(begin / poll + _SMALL) + 1
        while looks * poll <= now + _SMALL:
            at = looks * poll
            waiting = before + (after - before) * (at - begin) / step
            self._look(at, waiting)
            looks += 1
        self._before = after
        self._work_out(begin, now)
        if self.hosts is not None:
            self.hosts.ask(now, self.wanted)

    def _work_out(self, begin: float, now: float) -> None:
        """Work out what is paid for in a step: the starts, the work, and Jobs without a message."""
        starting = math.fsum(
            n * max(min(due, now) - max(begun, begin), 0.0) for begun, due, n in self._starts
        ) + math.fsum(
            n * max(min(due, now) - max(begun, begin), 0.0) for due, begun, n in self._launching
        )
        self._starts.clear()
        self._paid = (starting + self._worked) / (now - begin) + self._idle + self._placeless
        self._seconds += self._paid * (now - begin)

    def _look(self, now: float, waiting: float) -> None:
        """Start the Jobs that one look asks for."""
        rule, jobs = self.rule, self._jobs
        target, most = rule.target or 1.0, rule.max - rule.min
        messages = waiting + (self.inside if rule.metric == "backlog" else 0.0)
        self._messages = messages
        there = self.wanted
        idle = rule.idle.wakes_at if rule.idle is not None else 0.0
        self._asks = min(batches(messages, target), most)
        running = max(there - rule.min, 0.0)
        new = min(jobs.starts(self._asks, running, there - self.ready, most), messages)
        if rule.metric == "queue" and jobs.strategy != "accurate":
            # Messages in work are not counted, but the Jobs that do them are taken off. Many
            # starts are then followed by few, in turns that chance blurs and an average keeps.
            new, self._last = (new + self._last) / 2, new
        if messages <= idle and rule.min <= 0:
            new = 0.0
        # KEDA fills up to the minimum first and goes by the messages at the next look at which all
        # of these still run. That one comes within a few looks, so on average both hold.
        new = max(new, rule.min - there)
        if new > _SMALL:
            self._launch(now, new)
            self.changes.append(Change(now, there, there + new, messages, rule.metric))
