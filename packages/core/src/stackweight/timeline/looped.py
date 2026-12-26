"""One event loop in a container with a CPU limit.

A program that does one thing at a time (Node.js, one uvicorn process) runs at full speed on one CPU
like any other, until its container has used up the CPU time of a period
(:mod:`stackweight.timeline.sliced`). With 0.3 of a CPU, 10 ms of work take 10 ms when the loop is
free, not 33. Only a crowd that needs more than 30 ms within 100 ms stands still.

So the work that waits is the sum of two queues. The first is that of a loop without a limit, the
M/G/1 queue of Pollaczek and Khinchine. The second is what the limit holds back: the work of a
period beyond its CPU time, carried from one period to the next, less what one loop could not have
done anyway. Both are averages of unfinished work. In order of arrival, a request adds its whole
work to that while it waits and half of its square while it runs, which turns work into time. Nobody
is held up for longer than by a loop as slow as the limit.

A request can meet the limit twice: while it waits, and while it runs. The first happens to those
who find more work than the period has CPU time left, and lasts until the period ends and for as
many more periods as the queue needs. The second happens the more often the longer the request is.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from stackweight.timeline.distribution import Delayed, Gamma, OneOf, Sum
from stackweight.timeline.queueing import wait_scv
from stackweight.timeline.sharing import sizes
from stackweight.timeline.sliced import (
    USES,
    Held,
    between,
    beyond_limit,
    carried_over,
    in_window,
    queue_between,
    stops_alone,
    stops_on_average,
    used_within,
)

__all__ = ["Looped", "Turns", "looped"]

_MOMENTS: Final = 10
_PARTS: Final = 10
_CUTS: Final = tuple(-math.log(1 - n / _PARTS) for n in range(_PARTS))
_BROUGHT: Final = tuple(
    _PARTS * ((low + 1) * math.exp(-low) - ((high + 1) * math.exp(-high) if high else 0.0))
    for low, high in zip(_CUTS, (*_CUTS[1:], 0.0), strict=True)
)
"""An exponential amount of work, cut into parts that are as likely, and the average of each:
whether it fills a period is a yes or no, which a few points with unlike weights would get wrong."""


@dataclass(frozen=True, slots=True)
class Looped:
    """How requests are held up at such a loop. Times are in seconds.

    Attributes:
        delay: How long an average request is held up in all.
        free: The part of it that a loop without a limit has as well.
        meets: The share of the requests whose wait meets the limit.
        share: The part of the time that the loop stands still with work to do.
        length: How long it does so each time, on average.
        spread: The squared coefficient of variation of that length.
    """

    delay: float
    free: float
    meets: float
    share: float
    length: float
    spread: float


@dataclass(frozen=True, slots=True)
class Turns:
    """What a request of any size meets at such a loop. Times are in milliseconds.

    Attributes:
        meets: The chance that its wait meets the limit.
        long: How long it waits then, on average.
        long_spread: The squared coefficient of variation of that.
        waits: The chance that it waits when that does not happen.
        short: How long it waits then, on average.
        short_spread: The squared coefficient of variation of that.
        slower: How long a request stands still while it runs, over its own CPU time.
        length: How long it stands still each time.
        spread: The squared coefficient of variation of that.
        limit: The limit in CPUs.
        period: Time after which the CPU time is given again.
    """

    meets: float
    long: float
    long_spread: float
    waits: float
    short: float
    short_spread: float
    slower: float
    length: float
    spread: float
    limit: float
    period: float

    @staticmethod
    def of(
        found: Looped, limit: float, work: float, spread: float, use: float, delay: float,
        period: float = 100.0,
    ) -> Turns:  # fmt: skip
        """Put them together for requests that are held up for ``delay`` on average.

        Args:
            found: How such a loop holds requests up at this load.
            limit: The CPUs it may use on average.
            work: The average CPU time of a request.
            spread: The squared coefficient of variation of that work.
            use: The share of the limit in use.
            delay: How long an average request is held up now; less when the queue is shorter.
            period: Time after which the CPU time is given again.
        """
        rarer = min(1.0, delay / (found.delay * 1000)) if found.delay > 0 else 0.0
        busy, free = use * limit, found.free * 1000 * rarer
        itself = (
            max(1 - limit, 0.0) * period * stops_on_average(work, spread, limit, limit * period)
        )
        # It stands still as often while it runs as the loop does for all the work it gets done.
        running = max(found.share / busy * work if busy > 0 else 0.0, itself)
        running = min(running, max(1 / limit - 1, 0.0) * work, delay - free)
        # Those whose wait does not meet the limit had less before them than the period had CPU time
        # left: half of it, on average. That cuts the longer waits off.
        wait = found.free * 1000 / busy if busy > 0 else 0.0
        cut = limit * period / 2 / wait if wait > 0 else math.inf
        short = wait * (1 - cut / math.expm1(cut)) if cut < 100 else wait
        meets, long = min(found.meets * rarer, 1.0), 0.0
        if meets > 0:
            long = (delay - running - (1 - meets) * busy * rarer * short) / meets
            if long <= short:
                meets = long = 0.0
        others = delay - running - meets * long
        waits = (1 - meets) * busy * rarer
        return Turns(
            meets, long, _until(long, limit, period) if long > 0 else 1.0,
            busy * rarer, others / waits if waits > 0 else 0.0, wait_scv(busy, spread),
            max(running - itself, 0.0) / work, found.length * 1000, found.spread,
            limit, period,
        )  # fmt: skip

    def part(self, base: float, work: float, spread: float, visits: float = 1.0) -> Sum:
        """Return the time of a request that takes ``base`` with nothing else running.

        Args:
            base: The average time then.
            work: The part of it that is CPU time.
            spread: The squared coefficient of variation of the work.
            visits: How often it arrives.
        """
        once = work / visits
        classes = tuple(
            (
                size.share, base * size.mean, base * base * size.variance,
                work * size.mean * self.slower, 0.0,
                visits * stops_alone(once * size.mean, once * math.sqrt(size.variance), self.limit,
                                     self.limit * self.period) if self.limit < 1 else 0.0,
            )
            for size in sizes(spread)
        )  # fmt: skip
        rest = max(1 - self.limit, 0.0) * self.period
        running = Held(classes, 0.0, self.length, self.spread, rest)
        waiting = OneOf((
            (self.meets, Gamma(self.long, self.long_spread * self.long**2)),
            (1 - self.meets, Delayed(self.waits, self.short, self.short_spread)),
        ))  # fmt: skip
        if visits == 1:
            return Sum((running, waiting))
        # Several visits: their waits add up, so what they vary by does as well.
        return Sum((running, Gamma(visits * waiting.mean, visits * waiting.variance)))


def _until(mean: float, limit: float, period: float) -> float:
    """Return how much a wait that meets the limit varies.

    First the rest of a period: any part of one. What is left of the queue takes an exponential time
    more. It is done in whole periods as far as the loop stands still in them, which adds the
    variance of a number of periods that falls off by the same share each time.
    """
    rest = min(mean, period / 2)
    more = mean - rest
    whole = max(1 - limit, 0.0) * period * more
    return (rest * rest / 3 + more * more + whole) / (mean * mean)


def looped(limit: float, work: float, spread: float, use: float, period: float) -> Looped:
    """Return how requests are held up at one event loop with a CPU limit.

    Args:
        limit: The CPUs it may use on average, at most 1.
        work: Average CPU seconds of a request.
        spread: The squared coefficient of variation of that work.
        use: The share of the limit in use, below 1.
        period: Seconds after which the CPU time is given again.
    """
    if use <= 0 or work <= 0:
        return Looped(0.0, 0.0, 0.0, 0.0, period / 2, 0.3)
    use = min(max(use, USES[0]), USES[-1])
    after = min(bisect_right(USES, use), len(USES) - 1)
    size, varies = float(f"{work:.2g}"), round(max(spread, 0.05), 2)
    low = _looped(limit, size, varies, after - 1, period)
    part = (use - USES[after - 1]) / (USES[after] - USES[after - 1])
    if part <= 0:
        return low
    high = _looped(limit, size, varies, after, period)
    free = _free(limit, size, varies, use)
    held = queue_between(low.delay - low.free, high.delay - high.free, after, use)
    return Looped(
        free + held,
        free,
        between(low.meets, high.meets, part),
        between(low.share, high.share, part),
        low.length + (high.length - low.length) * part,
        low.spread + (high.spread - low.spread) * part,
    )


def _free(limit: float, work: float, spread: float, use: float) -> float:
    """Return how long a request waits at a loop without a limit (Pollaczek and Khinchine)."""
    busy = use * limit
    return busy * work * (1 + spread) / 2 / (1 - busy)


@lru_cache(maxsize=8192)
def _looped(limit: float, work: float, spread: float, step: int, period: float) -> Looped:
    use, allowed = USES[step], limit * period
    arriving, busy = use * limit / work, use * limit
    free = _free(limit, work, spread, use)
    chance, left = carried_over(allowed, work, spread, arriving, period)
    meets = share = square = held = 0.0
    ends = 1.0
    if chance >= 1e-6 and left > 0:
        meets, share, square, ends, held = _period(
            allowed, work, spread, arriving, period, chance, left, free * busy
        )
    length = max(share * period / ends, 1e-9)
    varies = min(max(square * period / ends / (length * length) - 1, 0.02), 1.0)
    # What a request is stopped for while it runs, for each second of its work. Long work has more
    # of the square, and so more of the unfinished work, than of the time.
    stops = min(share / busy, 1 / limit - 1)
    delay = free + held / busy - stops * work * (spread - 1) / 2
    itself = (1 - limit) * period * stops_on_average(work, spread, limit, allowed)
    # As much as a loop that is as slow as the limit, which gets the CPU time of a period evenly.
    # The real one is ahead of it: by all that a short crowd saves, or by half a standstill.
    slow = work / limit * (1 + use * (1 + spread) / 2 / (1 - use))
    ahead = (1 / limit - 1) * limit * slow * (1 - math.exp(-allowed / 2 / (limit * slow)))
    delay = min(max(delay, itself + free), slow - ahead - work)
    return Looped(max(delay, free), free, meets, share, length, varies)


def _period(
    allowed: float, work: float, spread: float, arriving: float, period: float, chance: float,
    left: float, queue: float,
) -> tuple[float, float, float, float, float]:  # fmt: skip
    """Follow one period from its start.

    Args:
        allowed: The CPU time it has.
        work: Average CPU seconds of a request.
        spread: The squared coefficient of variation of that work.
        arriving: Requests per second.
        period: Its length.
        chance: The chance that work is carried into it because of the limit.
        left: The average of that work.
        queue: The work that waits without a limit as well, on average.

    Returns:
        The share of the requests that find more work than the period has CPU time, the part of the
        time that nothing runs because it is used up, the average square of a standstill's length
        over all periods, the chance that one has begun by the end, and the work that the limit
        holds back at an average moment.
    """
    step, enough = period / _MOMENTS, max(allowed - queue, 0.1 * allowed)
    meets = share = square = ends = before = held = first = second = 0.0
    for n in range(_MOMENTS):
        now = (n + 0.5) * step
        done, squared = used_within(work, spread, now)
        first += arriving * done * step / 2
        second += arriving * squared * step / 2
        ran, count, most = done / work, arriving * now, min(now, allowed)
        seen = in_window(arriving, work, spread, now)
        more, beyond = beyond_limit(*seen, most)
        # Who waits does so for all the work before it, not only for what fits into the time so far.
        # Some of that was there when the period began: the rest of a request that ran.
        crowd = arriving * (now + work)
        size = arriving * work * (now + work * (1 + spread) / 2) / crowd
        sizes_squared = arriving * work * work * (1 + spread) * (now + work / 3) / crowd
        found = beyond_limit(crowd, size, sizes_squared, enough)[0]
        # What comes faster than one loop can work is in the queue without a limit already.
        faster, over = beyond_limit(*seen, now)
        held += (1 - chance) * max(beyond - most * more, 0.0) - max(over - now * faster, 0.0)
        stopped, meeting = (1 - chance) * more * (now >= allowed), (1 - chance) * found
        for node in _BROUGHT:
            brought, here = node * left, chance / _PARTS
            need = most - brought * ran
            more, beyond = (
                (1.0, first) if need <= 0
                else beyond_limit(count, first / count, second / count, need)
            )  # fmt: skip
            held += here * (beyond - need * more + brought * (1 - ran))
            stopped += here * more * (now >= allowed)
            need = enough - brought
            meeting += here * (
                1.0 if need <= 0 else beyond_limit(crowd, size, sizes_squared, need)[0]
            )
        before, ends = ends, stopped
        meets += meeting
        share += stopped
        square += 2 * stopped * (period - now)
        first += arriving * done * step / 2
        second += arriving * squared * step / 2
    ends = min(ends + (ends - before) / 2, 1.0)  # the last moment is half a step before the end
    return (
        meets / _MOMENTS, share / _MOMENTS, square / _MOMENTS, max(ends, 1e-9),
        max(held / _MOMENTS, 0.0),
    )  # fmt: skip
