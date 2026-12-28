"""Waiting because of a CPU limit that the kernel enforces in slices.

A container with a limit of half a CPU is not half as fast. It runs at full speed, on as many
CPUs as it has threads, until it has used 50 ms of CPU time within 100 ms; then it stands still
until the next period begins (the CFS quota of Linux). So at a low load a request is not
slowed at all, and a burst that would share one CPU politely is over in a moment or stops dead.

What a period cannot do is carried to the next one. That is Lindley's recursion for a queue in
discrete time, and Spitzer's identity (1956) gives the chance and the average of what is
carried from the sums of the work of 1, 2, 3 ... periods (:func:`carried_over`). From there one
period is followed from its start (:func:`_period`): when its CPU time is used up, how long the
standstill lasts then, and how much work stands still on average. Work left over is requests
left over, so Little's law gives the average delay.

A request is held up in two ways. It may arrive during a standstill and wait for the end of it.
And it may be stopped while it runs. With half a CPU 120 ms of work take three periods also when
nobody else is there, and that is certain (:func:`stops_alone`). The more requests use the CPU time
with it, the more often it is stopped besides. How often is a Poisson number around a level that
differs from one crowd to the next, as the delay on a shared CPU does
(:mod:`stackweight.timeline.sharing`), so most requests are not held up by others at all while a few
stand still for many periods. :class:`Pauses` puts the three together.
"""

from __future__ import annotations

import cmath
import math
from bisect import bisect_right
from functools import lru_cache
from typing import Final, NamedTuple

from stackweight.timeline.distribution import Transform, gamma_share
from stackweight.timeline.queueing import erlang_c
from stackweight.timeline.sharing import sizes

__all__ = [
    "LAGUERRE",
    "USES",
    "Held",
    "Pauses",
    "Standstill",
    "between",
    "beyond_limit",
    "carried_over",
    "in_window",
    "queue_between",
    "shorter",
    "standstill",
    "stops_alone",
    "stops_on_average",
    "used_within",
]

_FEW: Final = 12
"""Sums of so many periods are taken one by one, longer ones in growing steps."""
_WIDER: Final = 0.2
"""How much longer each of those steps is than the ones before it."""
_MOMENTS: Final = 10
"""Moments of a period that are looked at."""
_COUNTED: Final = 20
"""Up to so many requests on average their number is counted out; with more the sum of their work is
taken as gamma distributed."""
LAGUERRE: Final = (
    (0.3225476896, 0.6031541043),
    (1.7457611012, 0.3574186924),
    (4.5366202969, 0.0388879085),
    (9.3950709123, 0.0005392947),
)
"""Gauss-Laguerre points and weights for an average over an exponential amount."""
USES: Final = (
    0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8,
    0.84, 0.88, 0.91, 0.94, 0.96, 0.98, 0.995,
)  # fmt: skip
"""Shares of the limit that are worked out; between them the figures are interpolated."""
_NONE: Final = 1e-12
_PERIODS: Final = 1e8
"""Most periods that are looked back on for work left over. Near a full limit it takes about
``1 / (1 - use) ** 2`` of them, times the periods that a request takes."""


class Standstill(NamedTuple):
    """How a container with a CPU limit stands still.

    Attributes:
        delay: How long an average request is held up in all, in seconds.
        share: The part of the time that the container stands still.
        length: How long it does so each time, on average, in seconds.
        spread: The squared coefficient of variation of that length.
        carried: The chance that a period begins with work left over from the one before.
    """

    delay: float
    share: float
    length: float
    spread: float
    carried: float


class Pauses(NamedTuple):
    """What requests of any size meet in such a container. Times are in milliseconds.

    Attributes:
        share: The part of requests that arrive during a standstill.
        length: The average length of one.
        spread: The squared coefficient of variation of that length.
        slower: The time a request is stopped because of others, over its own CPU time.
        carried: The chance that a period begins with work left over.
        changes: How many times the crowd becomes another one while a request is there, for one of
            a millisecond.
        limit: The limit in CPUs.
        allowed: The CPU time of a period.
        rest: How long the container stands still after a request that used it up by itself.
    """

    share: float
    length: float
    spread: float
    slower: float
    carried: float
    changes: float
    limit: float
    allowed: float
    rest: float

    @staticmethod
    def of(
        found: Standstill,
        limit: float,
        work: float,
        spread: float,
        use: float,
        delay: float,
        period: float = 100.0,
    ) -> Pauses:
        """Put them together for requests that are held up for ``delay`` on average.

        Args:
            found: How the container stands still.
            limit: The CPUs it may use on average.
            work: The average CPU time of a request.
            spread: The squared coefficient of variation of that work.
            use: The share of the limit in use.
            delay: How long an average request is held up.
            period: Time after which the CPU time is given again.
        """
        length = found.length * 1000
        arrives = found.share * length * (1 + found.spread) / 2
        # A shorter queue than usual: both ways to be held up are rarer.
        rarer = min(1.0, delay / (found.delay * 1000)) if found.delay > 0 else 0.0
        allowed, rest = limit * period, max(1 - limit, 0.0) * period
        itself = rest * stops_on_average(work, spread, limit, allowed)
        servers = max(1, math.ceil(limit - 1e-9))
        slack = 1 - min(use, 0.995)
        longer = 1 + erlang_c(servers, 1 - slack) / (servers * slack)
        return Pauses(
            found.share * rarer,
            length,
            found.spread,
            max(delay - itself - arrives * rarer, 0.0) / work,
            found.carried,
            # As at a CPU that is as slow as the limit: Ott's limit for long work (1984).
            longer * servers * slack * slack / (work * (1 + spread) / 2),
            limit,
            allowed,
            rest,
        )

    def _crowds(self, work: float) -> float:
        """Return how much the number of stops varies from one crowd to the next, squared.

        A short request meets one: none, or an exponential amount of work left over. A long one sees
        it change and pays close to the average.
        """
        if self.carried <= 0:
            return 0.0
        seen = work * self.changes
        kept = 1 - seen / 3 if seen < 1e-3 else 2 * (math.exp(-seen) - 1 + seen) / (seen * seen)
        return (2 - self.carried) / self.carried * kept

    def part(self, base: float, work: float, spread: float, visits: float = 1.0) -> Held:
        """Return the time of a request that takes ``base`` with nothing else running.

        Args:
            base: The average time then.
            work: The part of it that is CPU time.
            spread: The squared coefficient of variation of the work.
            visits: How often it arrives.
        """
        classes = tuple(
            (
                size.share,
                base * size.mean,
                base * base * size.variance,
                work * size.mean * self.slower,
                self._crowds(work * size.mean),
                stops_alone(
                    work * size.mean, work * math.sqrt(size.variance), self.limit, self.allowed
                )
                if self.rest > 0
                else 0.0,
            )
            for size in sizes(spread)
        )
        return Held(classes, self.share, self.length, self.spread, self.rest, visits)


class Held(NamedTuple):
    """The time of a request in a container with a CPU limit, by the size of its work.

    Attributes:
        classes: For each size: its share, average time and variance with nothing else running, how
            long others stop it on average, how much that varies with the crowd, and how often it
            stops itself.
        share: The part of requests that arrive during a standstill.
        length: The average length of a standstill.
        spread: The squared coefficient of variation of that length.
        rest: How long one lasts that a request has caused by itself.
        visits: How often a request arrives.
    """

    classes: tuple[tuple[float, float, float, float, float, float], ...]
    share: float
    length: float
    spread: float
    rest: float = 0.0
    visits: float = 1.0

    @property
    def mean(self) -> float:
        """The average."""
        stops = sum(c[0] * (c[1] + c[3] + c[5] * self.rest) for c in self.classes)
        return stops + self.visits * self.share * self.length * (1 + self.spread) / 2

    @property
    def variance(self) -> float:
        """The variance."""
        each = self.length * (1 + self.spread)
        first = second = 0.0
        for share, time, varies, stopped, crowds, itself in self.classes:
            whole = time + stopped + itself * self.rest
            first += share * whole
            grown = varies * ((time + stopped) / time) ** 2 if time > 0 else 0.0
            part = itself - math.floor(itself)
            grown += part * (1 - part) * self.rest * self.rest
            second += share * (whole * whole + grown + stopped * each + crowds * stopped * stopped)
        waits = self.share * each / 2
        return second - first * first + self.visits * (self.share * each * each / 3 - waits * waits)

    @property
    def offset(self) -> float:
        """Zero."""
        return 0.0

    def transform(self) -> Transform | None:
        """Return the transform: the wait at the door times that of the stopped work."""
        exp, log = cmath.exp, cmath.log
        length, share, visits, rest = self.length, self.share, self.visits, self.rest
        fits = 1 / self.spread
        scale = length * self.spread
        terms: list[tuple[float, float, float, float, float, float, int, float]] = []
        for part, time, varies, stopped, crowds, itself in self.classes:
            rigid = varies <= 1e-9 * time * time
            stops = stopped / length
            terms.append((
                part, time if rigid else varies / time, 0.0 if rigid else -time * time / varies,
                stops, crowds * stops, -1 / crowds if crowds > 1e-9 else 0.0,
                math.floor(itself), itself - math.floor(itself),
            ))  # fmt: skip

        def product(s: complex) -> complex:
            # A standstill, and what is left of one at a random moment of it.
            going = 1 - exp(-fits * log(1 + s * scale))
            alone = exp(-s * rest)
            total = 0j
            for part, size, power, stops, mixed, turns, sure, more in terms:
                own = exp(power * log(1 + s * size)) if power else exp(-s * size)
                own *= exp(turns * log(1 + mixed * going)) if turns else exp(-stops * going)
                if sure or more:
                    own *= alone**sure * (1 - more + more * alone)
                total += part * own
            door = 1 - share + share * going / (s * length)
            return total * (door if visits == 1 else exp(visits * log(door)))

        return product


def stops_alone(work: float, deviation: float, limit: float, allowed: float) -> float:
    """Return how often a request uses up the CPU time of a period by itself, on average.

    It does so once when the work is more than ``allowed`` and the period has not ended before. For
    ``limit`` of all requests one ends meanwhile, which gives them a part of ``allowed`` for free.

    Args:
        work: Its average CPU time.
        deviation: The standard deviation of that, evenly spread around it.
        limit: The limit in CPUs, below 1.
        allowed: The CPU time of a period.
    """
    low = max(work - math.sqrt(3) * deviation, 0.0) / allowed
    high = max((work + math.sqrt(3) * deviation) / allowed, low + 1e-9)
    if high <= 1:
        return 0.0
    wide = high - low

    def stopped(size: float) -> float:
        """Return the sum of the stops of all sizes up to this one: a staircase, added up."""
        steps = math.floor(size)
        return steps * (steps - 1) / 2 + steps * (size - steps)

    first = (stopped(high) - stopped(low)) / wide
    part = (max(high - 1, 0.0) ** 2 - max(low - 1, 0.0) ** 2) / 2 / wide
    return (1 - limit) * first + limit * part


def stops_on_average(work: float, spread: float, limit: float, allowed: float) -> float:
    """Return the same over requests of all sizes."""
    if limit >= 1 or work <= 0:
        return 0.0
    return sum(
        size.share * stops_alone(work * size.mean, work * math.sqrt(size.variance), limit, allowed)
        for size in sizes(spread)
    )


def standstill(
    limit: float, work: float, spread: float, use: float, period: float, machine: float = 4.0
) -> Standstill:
    """Return how requests are held up in a container with a CPU limit.

    Args:
        limit: The CPUs it may use on average.
        work: Average CPU seconds of a request.
        spread: The squared coefficient of variation of that work.
        use: The share of the limit in use, below 1.
        period: Seconds after which the CPU time is given again.
        machine: The CPUs of the machine under it, which all requests that stood still ask for when
            a period begins. At least twice the limit is taken for granted.
    """
    if use <= 0 or work <= 0:
        return Standstill(0.0, 0.0, period / 2, 0.3, 0.0)
    use = min(max(use, USES[0]), USES[-1])
    after = min(bisect_right(USES, use), len(USES) - 1)
    machine = max(machine, 2 * limit)
    size, varies = float(f"{work:.2g}"), round(max(spread, 0.05), 2)
    low = _standstill(limit, size, varies, after - 1, period, machine)
    part = (use - USES[after - 1]) / (USES[after] - USES[after - 1])
    if part <= 0:
        return low
    high = _standstill(limit, size, varies, after, period, machine)

    # How often it stands still grows by leaps; how long it does then hardly changes.
    return Standstill(
        queue_between(low.delay, high.delay, after, use),
        between(low.share, high.share, part),
        low.length + (high.length - low.length) * part,
        low.spread + (high.spread - low.spread) * part,
        low.carried + (high.carried - low.carried) * part,
    )


def shorter(
    limit: float, work: float, spread: float, use: float, period: float, delay: float,
    waiting: float, chance: float,
) -> float:  # fmt: skip
    """Return how long requests are held up when a balancer keeps the queues of containers short.

    What a request stops for by itself stays. The rest is a queue, and a container with CPU time
    left is ahead of a CPU that is as slow as the limit: by all the CPU time of a period when it
    begins, by none at its end. Only a line longer than that stands still. A line falls off
    exponentially, so of short ones hardly any is left, and a balancer that makes a line half as
    long saves more than half of the standstills. Work that takes the CPU time of many periods is
    held up as at a slower CPU.

    Args:
        limit: The CPUs it may use on average.
        work: Average CPU seconds of a request.
        spread: The squared coefficient of variation of that work.
        use: The share of the limit in use, below 1.
        period: Seconds after which the CPU time is given again.
        delay: How long requests are held up when they are handed out at random.
        waiting: The line at a CPU without slices, over that with requests handed out at random.
        chance: The same for the chance that somebody waits there.
    """
    itself = max(1 - limit, 0.0) * period * stops_on_average(work, spread, limit, limit * period)
    others = max(delay - itself, 0.0)
    if waiting <= 0 or others <= 0:
        return min(itself, delay)
    # The CPU time of a period over the work in line where there is a line.
    line = (1 + spread) / 2 / max(1 - use, 1e-3)
    before = limit * period / work / line
    return min(itself, delay) + others * waiting * _late(before * chance / waiting) / _late(before)


def _late(ahead: float) -> float:
    """Return what is left of an exponential line for a CPU that is ahead by up to so much."""
    return -math.expm1(-ahead) / ahead if ahead > 1e-9 else 1.0


def between(low: float, high: float, part: float) -> float:
    """Return a figure between two that are far apart, as it is on a logarithmic scale."""
    return math.exp(math.log(low + _NONE) * (1 - part) + math.log(high + _NONE) * part)


def queue_between(low: float, high: float, after: int, use: float) -> float:
    """Return a delay between those of two neighbours in :data:`USES`.

    A delay grows as ``1 / (1 - use)`` does, so only what is left without that is interpolated.

    Args:
        low: The delay at the lower one.
        high: The delay at the higher one.
        after: The place of the higher one.
        use: The use between them.
    """
    below, above = USES[after - 1], USES[after]
    part = (use - below) / (above - below)
    return between(low * (1 - below), high * (1 - above), part) / (1 - use)


@lru_cache(maxsize=8192)
def _standstill(
    limit: float, work: float, spread: float, step: int, period: float, machine: float
) -> Standstill:
    use = USES[step]
    allowed = limit * period
    arriving = use * limit / work
    chance, left = carried_over(allowed, work, spread, arriving, period)
    if chance < 1e-6 or left <= 0:
        return Standstill(0.0, 0.0, period / 2, 0.3, 0.0)
    share, square, ends, frozen = _period(
        allowed, work, spread, arriving, period, machine, chance, left
    )
    length = share * period / ends
    varies = min(max(square * period / ends / (length * length) - 1, 0.02), 1.0)
    # Whatever shares a CPU evenly is met at every point of its work with the same chance, so what
    # it has left is that of a renewal process seen at a random moment.
    held = frozen / (work * (1 + spread) / 2)
    delay = min(held / arriving, _smooth(limit, work, use, period))
    itself = (1 - limit) * period * stops_on_average(work, spread, limit, allowed)
    return Standstill(max(delay, itself), share, length, varies, chance)


def carried_over(
    allowed: float, work: float, spread: float, arriving: float, period: float
) -> tuple[float, float]:
    """Return the chance that a period leaves work to the next, and the average of it."""
    over = left = 0.0
    begin = 0.5  # one term of a sum is as much as half a step to both sides of it
    while begin < _PERIODS:
        width = 1.0 if begin < _FEW else begin * _WIDER
        k = begin + width / 2
        begin += width
        most = k * allowed
        above, beyond = beyond_limit(*in_window(arriving, work, spread, k * period), most)
        carried = max(beyond - most * above, 0.0)
        over += width * above / k
        left += width * carried / k
        if width * carried / k < 1e-4 * left or above < 1e-9:
            break
    chance = 1 - math.exp(-over)
    return chance, left / chance if chance > 0 else 0.0


def _period(
    allowed: float,
    work: float,
    spread: float,
    arriving: float,
    period: float,
    machine: float,
    chance: float,
    left: float,
) -> tuple[float, float, float, float]:
    """Follow one period from its start.

    Args:
        allowed: The CPU time it has.
        work: Average CPU seconds of a request.
        spread: The squared coefficient of variation of that work.
        arriving: Requests per second.
        period: Its length.
        machine: The CPUs of the machine it runs on.
        chance: The chance that work is carried into it.
        left: The average of that work.

    Returns:
        The part of the time that nothing runs because the CPU time is used up, the average square
        of a standstill's length over all periods, the chance that one has begun by the end, and
        the work that is held up at an average moment.
    """
    step = period / _MOMENTS
    share = square = ends = before = frozen = first = second = 0.0
    for n in range(_MOMENTS):
        now = (n + 0.5) * step
        done, squared = used_within(work, spread, now)
        first += arriving * done * step / 2
        second += arriving * squared * step / 2
        ran = done / work
        count = arriving * now
        # The machine's CPUs do no more than this by now, however many requests there are.
        most = min(machine * now, allowed)
        stops = float(machine * now >= allowed)
        # Nothing was carried: what runs is new, or was running when the period began.
        used, beyond = beyond_limit(*in_window(arriving, work, spread, now), most)
        before, ends = ends, (1 - chance) * used * stops
        frozen += (1 - chance) * max(beyond - most * used, 0.0)
        for node, weight in LAGUERRE:
            carried, here = node * left, chance * weight
            need = most - carried * ran
            if need <= 0:
                used, beyond = 1.0, first
            else:
                used, beyond = beyond_limit(count, first / count, second / count, need)
            ends += here * used * stops
            frozen += here * (beyond - need * used + carried * (1 - ran))
        share += ends
        square += 2 * ends * (period - now)
        first += arriving * done * step / 2
        second += arriving * squared * step / 2
    ends = min(ends + (ends - before) / 2, 1.0)  # the last moment is half a step before the end
    return share / _MOMENTS, square / _MOMENTS, max(ends, 1e-9), frozen / _MOMENTS


@lru_cache(maxsize=16384)
def used_within(work: float, spread: float, time: float) -> tuple[float, float]:
    """Return what a request has used after ``time`` at full speed: the average and the square."""
    variance = spread * work * work
    scale = spread * work
    more = 1 - gamma_share(work, variance, time)
    once = gamma_share(work + scale, variance + scale**2, time)
    twice = gamma_share(work + 2 * scale, variance + 2 * scale**2, time)
    return work * once + time * more, work * work * (1 + spread) * twice + time * time * more


@lru_cache(maxsize=16384)
def _touched(work: float, spread: float, time: float) -> float:
    """Return the square of what requests use within a window, for one a second."""
    if time > 5 * work:
        square = (1 + spread) * work * work
        return square * (time - (1 + 2 * spread) * work / 3)
    total = 0.0
    for n in range(20):
        x = (n + 0.5) * time / 20
        done, squared = used_within(work, spread, x)
        # Those that begin in the window, and those that were running when it began.
        total += squared + 2 * x * (work - done)
    return total * time / 20


def in_window(
    arriving: float, work: float, spread: float, time: float
) -> tuple[float, float, float]:
    """Return the requests that run in a window, and the average and square of what each uses."""
    count = arriving * (time + work)
    return count, arriving * work * time / count, arriving * _touched(work, spread, time) / count


def beyond_limit(count: float, each: float, square: float, most: float) -> tuple[float, float]:
    """Return the chance that a random number of requests uses more than ``most``.

    The second figure is the average of what they use when they do, and nothing when they don't.

    Args:
        count: Their average number.
        each: What one uses on average.
        square: The mean square of that.
        most: The CPU time there is.
    """
    if count > _COUNTED:
        mean, scale = count * each, square / each
        variance = count * square
        beyond = 1 - gamma_share(mean + scale, variance + scale * scale, most)
        return 1 - gamma_share(mean, variance, most), mean * beyond
    variance = max(square - each * each, 1e-6 * each * each)
    scale = variance / each
    chance, share, beyond = math.exp(-count), 0.0, 0.0
    for n in range(1, int(count + 6 * math.sqrt(count)) + 8):
        chance *= count / n
        if chance < 1e-7 and n > count:
            break
        mean = n * each
        share += chance * (1 - gamma_share(mean, n * variance, most))
        more = 1 - gamma_share(mean + scale, n * variance + scale * scale, most)
        beyond += chance * mean * more
    return share, beyond


def _smooth(limit: float, work: float, use: float, period: float) -> float:
    """Return the most a request can be delayed: as much as by a slower CPU without slices.

    The CPU time of a period comes at its beginning, so at any moment at least as much is done as
    on a CPU that is as slow as the limit all the time (processor sharing, whose average is that of
    M/M/c). With less than one CPU it is ahead of that by half of the time it stands still, for
    work that takes a period's CPU time or more.
    """
    servers = max(1, math.ceil(limit - 1e-9))
    alone = work * servers / limit
    shared = alone * (1 + erlang_c(servers, use) / (servers * (1 - use)))
    ahead = max(1 - limit, 0.0) * period / 2 * min(1.0, work / (limit * period))
    return max(shared - ahead - work, 0.0)
