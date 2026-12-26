"""Workers that take several messages at once and work on them one after the other.

A worker that asks a queue for messages gets up to ten in one answer (SQS), a hundred (Service
Bus) or a thousand (Pub/Sub). It then works through them alone. A message in its hands waits
behind the others of its batch, even when another worker has run out of work meanwhile, so
fewer workers are busy than messages would allow.

The number of messages goes up and down one at a time whatever the batches are, so the whole
queue is a birth and death process as soon as it is known how many workers are busy with ``n``
messages there. :func:`batches` finds that from a small chain. Its state is the messages there
and, while some workers are idle, how many are busy; once none is, how many messages are still
in the line. What is left out is how the messages in hand are divided. Seen alone, a worker with
a batch of ``k`` has ``k``, ``k - 1`` ... 1 of them left for equally long, so ``r`` are left as
often as batches of ``r`` or more are taken, and the workers are taken as independent but for
their sum. The sizes of the batches come out of the chain, so it is solved again with them.

Times are those of exponential work, in units of the work on one message.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import astuple, dataclass
from functools import lru_cache
from operator import mul
from typing import Final

__all__ = ["Batches", "batches"]

_AT: Final = 0.85
"""The load at which the chain is solved. With as many messages there, a busier system has almost
as many busy workers as a quieter one; how often there are that many is worked out for each load."""
_FOLLOWED: Final = 8
"""Workers that are followed; more of them behave alike with as many messages for each."""
_LARGEST: Final = 16
"""The largest batch that is followed."""
_SWEEPS: Final = 60
_CLOSE: Final = 5e-4


@dataclass(frozen=True, slots=True)
class Batches:
    """What happens with 0, 1, 2, ... messages there; the last entry leads on evenly.

    Attributes:
        busy: Workers that are busy, on average.
        full: The chance that none is idle, which a message that comes finds.
        wait: How long that message then waits until its own work begins, 0 when it doesn't.
        square: The average square of that time.
        others: How many others are in the batch of a message, times the messages that are taken
            from the line per unit of time.
        others_square: The same with the square of the others.
    """

    busy: tuple[float, ...]
    full: tuple[float, ...]
    wait: tuple[float, ...]
    square: tuple[float, ...]
    others: tuple[float, ...]
    others_square: tuple[float, ...]


def _last_ones(workers: int, size: int, left: Sequence[float]) -> list[list[float]]:
    """Return the chance that a busy worker is at its last message.

    Args:
        workers: The workers.
        size: The largest batch.
        left: How often a worker has 1, 2, ... messages left.

    Returns:
        By busy workers and messages in their hands.
    """
    out: list[list[float]] = [[]]
    turned = left[::-1]
    ways = [1.0]
    for busy in range(1, workers + 1):
        # ``padded[h]`` is ``ways[h - size]``: the others hold ``h - r`` when this one has ``r``.
        padded = [0.0] * size + ways + [0.0] * size
        found = [math.sumprod(turned, padded[h : h + size]) for h in range(busy * size + 1)]
        ends = [left[0] * padded[h + size - 1] / x if x > 0 else 0.0 for h, x in enumerate(found)]
        out.append(ends)
        top = max(found)
        ways = [x / top for x in found]
    return out


class _Chain:
    """The messages there, and who is busy or in line.

    Attributes:
        idle: By messages there: how likely 0, 1, ... busy workers are while some are idle.
        line: By messages there: how likely 0, 1, ... messages in line are while none is.
        busy: Busy workers on average, by messages there.
    """

    def __init__(self, workers: int, size: int) -> None:
        self.workers, self.size = workers, size
        most = self.most = min(workers * size, 4 * workers + 2 * size) + size
        self.arriving = _AT * workers
        self.idle = [[0.0] * (workers + 1) for _ in range(most + 1)]
        self.line = [[0.0] * (most + 2) for _ in range(most + 1)]
        self.idle[0][0] = 1.0
        for n in range(1, most + 1):
            if n < workers:
                self.idle[n][n] = 1.0
            else:
                self.line[n][max(0, n - workers * size)] = 1.0
        self.busy = [float(min(n, workers)) for n in range(most + 1)]
        self.last: list[list[list[float]]] = []
        self.ends: list[list[float]] = []

    def solve(self) -> Batches:
        """Find the chances at every number of messages, and with them the sizes of batches.

        What a worker has left goes with the number of messages there, but less than one for one:
        it took them a while ago, and batches that take long are met more often than others. So
        the chain is solved with the batches of all times and with those of the time in question.
        Each gives the average wait twice, from the messages there (Little's law) and from what
        is ahead of one of them. The two have to be the same, which fixes the share of each.
        """
        self._settle([[1.0] * self.size] * (self.most + 1))
        self._settle(self._left(self.taken(), always=True))
        one = self._found()
        self._settle(self._left(self.taken(), always=False))
        two = self._found()
        first, second = self._little(one), self._little(two)
        share = first / (first - second) if first * second < 0 else float(first**2 > second**2)
        return Batches(*(
            tuple(x + share * (y - x) for x, y in zip(a, b, strict=True))
            for a, b in zip(astuple(one), astuple(two), strict=True)
        ))  # fmt: skip

    def _settle(self, left: list[list[float]]) -> None:
        """Solve the chain with what workers have left, by messages there."""
        if left.count(left[0]) == len(left):
            self.last = [_last_ones(self.workers, self.size, left[0])] * len(left)
        else:
            self.last = [_last_ones(self.workers, self.size, x) for x in left]
        beyond = [0.0] * (self.most + 2)
        self.ends = [[self.workers * x for x in last[self.workers]] + beyond for last in self.last]
        for _ in range(_SWEEPS):
            if self._sweep() < _CLOSE:
                break

    def _little(self, found: Batches) -> float:
        """Return how much longer messages wait by Little's law than by what is ahead of them."""
        chance, line, wait = 1.0, 0.0, found.wait[0]
        for n in range(1, self.most + 1):
            chance *= self.arriving / found.busy[n]
            line += chance * (n - found.busy[n])
            wait += chance * found.wait[n]
        return line / self.arriving - wait

    def _sweep(self) -> float:
        """Balance each number of messages with those next to it; return the largest change."""
        workers, size, most = self.workers, self.size, self.most
        change = 0.0
        for n in range(1, most + 1):
            # As many come to ``n`` from below as go back, and the same above.
            below = self.busy[n]
            before, came = self.idle[n - 1], self.line[n - 1]
            up = above = 0.0
            after, line = before, came
            last, ends = self.last[n], self.ends[n]
            if n < most:
                up, above = self.arriving, self.arriving / self.busy[n + 1]
                after, line = self.idle[n + 1], self.line[n + 1]
                last, ends = self.last[n + 1], self.ends[n + 1]
            idle = [0.0] * (workers + 1)
            for b in range((n + size - 1) // size, min(n, workers - 1) + 1):
                into = below * before[b - 1]
                if above and n < b * size:
                    into += above * after[b] * b * (1 - last[b][n + 1])
                if above and b + 1 < workers:
                    into += above * after[b + 1] * (b + 1) * last[b + 1][n + 1]
                elif above:
                    into += above * line[0] * ends[n + 1]
                idle[b] = into / (up + b)
            waiting: list[float] = []
            if n >= workers:
                waiting = [below * x for x in (before[workers - 1], *came[: n - workers])]
                if above:
                    # With ``q`` in line the other ``n + 1 - q`` are in hand.
                    stay = map(mul, line, [workers - x for x in ends[workers : n + 2][::-1]])
                    waiting = [x + above * y for x, y in zip(waiting, stay, strict=False)]
                    fetch = map(mul, line[size:], ends[workers : max(n + 2 - size, workers)][::-1])
                    for q, x in enumerate(fetch):
                        waiting[q] += above * x
                    rest = range(1, min(size, n + 2 - workers))  # one worker takes all of these
                    waiting[0] += above * sum(line[q] * ends[n + 1 - q] for q in rest)
                waiting = [x / (up + workers) for x in waiting]
            total = sum(idle) + sum(waiting)
            self.idle[n] = [x / total for x in idle]
            self.line[n] = [x / total for x in waiting] + [0.0] * (most + 2 - len(waiting))
            busy = sum(b * x for b, x in enumerate(self.idle[n])) + workers * sum(self.line[n])
            change = max(change, abs(busy - self.busy[n]))
            self.busy[n] = busy
        return change

    def taken(self) -> list[list[float]]:
        """Return how often batches of 0, 1, 2, ... are taken, by messages there."""
        out: list[list[float]] = []
        chance = 1.0
        for n in range(self.most + 1):
            sizes = [0.0] * (self.size + 1)
            if n:
                sizes[1] = chance * self.arriving * sum(self.idle[n - 1])
                chance *= self.arriving / self.busy[n]
            for q in range(1, n - self.workers + 1):
                sizes[min(q, self.size)] += chance * self.line[n][q] * self.ends[n][n - q]
            out.append(sizes)
        return out

    def _left(self, taken: list[list[float]], *, always: bool) -> list[list[float]]:
        """Return how often a worker has 1, 2, ... messages left, by messages there.

        A worker with ``r`` left of ``k`` took them while it and each of the others finished
        ``k - r``. Meanwhile about as many came, so the number there has wandered like a random
        walk of that many steps up and down.

        Args:
            taken: How often batches are taken, from :meth:`taken`.
            always: Take the same at every number of messages, the average.
        """
        workers, size, most = self.workers, self.size, self.most
        if always:
            whole = [sum(x) for x in zip(*taken, strict=True)]
            return [[sum(whole[r:]) for r in range(1, size + 1)]] * (most + 1)
        out = [[1e-12] * size for _ in range(most + 1)]
        for done in range(size):
            drift = round((workers - self.arriving) * done)
            steps = (workers + self.arriving) * done
            far = round(2.5 * math.sqrt(steps))
            weights = [math.exp(-(d * d) / 2 / steps) if d else 1.0 for d in range(-far, far + 1)]
            all_of_it, width = sum(weights), len(weights)
            for k in range(done + 1, size + 1):
                row = [x[k] / all_of_it for x in taken]
                if max(row) <= 0:
                    continue
                padded = [0.0] * far + row + [0.0] * (far + drift + 1)
                for n in range(most + 1):
                    begin = n + drift
                    out[n][k - done - 1] += math.sumprod(weights, padded[begin : begin + width])
        return out

    def _found(self) -> Batches:
        """Return the averages at every number of messages."""
        workers, size, most = self.workers, self.size, self.most
        first, second = self._waits()
        full, wait, square = [0.0] * (most + 1), [0.0] * (most + 1), [0.0] * (most + 1)
        others, others_square = [0.0] * (most + 1), [0.0] * (most + 1)
        for n in range(workers, most + 1):
            line = self.line[n]
            full[n] = sum(line)
            for q in range(max(0, n - workers * size), n - workers + 1):
                here = line[q]
                wait[n] += here * first[q][n - q]
                square[n] += here * second[q][n - q]
                if q:
                    together, rate = min(q, size), here * self.ends[n][n - q]
                    others[n] += rate * together * (together - 1)
                    others_square[n] += rate * together * (together - 1) ** 2
        return Batches(
            tuple(self.busy), tuple(full), tuple(wait), tuple(square),
            tuple(others), tuple(others_square),
        )  # fmt: skip

    def _waits(self) -> tuple[list[list[float]], list[list[float]]]:
        """Return the wait of a message and its square, by messages in line and in hand.

        Who comes later doesn't matter to it. The next message is finished after ``1 / workers``;
        when that was the last one of a batch, its worker takes ``size`` more, and the message has
        those before it in the batch to wait for, or fewer in line.
        """
        workers, size = self.workers, self.size
        top = workers * size
        step = 1 / workers
        first: list[list[float]] = []
        second: list[list[float]] = []
        for q in range(self.most + 1):
            one, two = [0.0] * (top + 1), [0.0] * (top + 1)
            for h in range(workers, top + 1):
                last = self.ends[min(h + q, self.most)][h] * step
                if q < size:  # its own batch is the next one
                    then, square = float(q), float(q + q * q)
                elif last > 0:
                    then = first[q - size][h - 1 + size]
                    square = second[q - size][h - 1 + size]
                else:
                    then = square = 0.0
                mean = last * then + (1 - last) * one[h - 1]
                one[h] = step + mean
                two[h] = 2 * step * one[h] + last * square + (1 - last) * two[h - 1]
            first.append(one)
            second.append(two)
        return first, second


@lru_cache(maxsize=512)
def batches(workers: int, size: int) -> Batches:
    """Return what happens at each number of messages when workers take batches.

    Args:
        workers: Workers that ask the same queue.
        size: Most messages one of them takes at once.
    """
    if workers <= _FOLLOWED:
        return _Chain(workers, min(size, _LARGEST)).solve()
    return _more_workers(batches(_FOLLOWED // 2, size), batches(_FOLLOWED, size), workers)


def _more_workers(half: Batches, few: Batches, workers: int) -> Batches:
    """Return the same for more workers than are followed.

    What chance does to many workers goes with the square root of their number (Halfin and Whitt,
    1981): how many are idle, how far the messages are from the number of workers when that
    happens, and one over how long a message waits. A wait as such, for the end of a long batch, is
    not shorter, only rarer. Measured so, the figures of ``_FOLLOWED``
    workers and of half as many differ by little, and what is left of that goes with one over
    the same root. That leads on to any number.
    """
    root, first, second = (math.sqrt(x) for x in (workers, _FOLLOWED // 2, _FOLLOWED))
    farther = (1 / second - 1 / root) / (1 / first - 1 / second)
    count = round(workers + root * (len(few.busy) - 1 - _FOLLOWED) / second)

    def lead_on(one: Sequence[float], two: Sequence[float]) -> list[float]:
        out = []
        for n in range(count + 1):
            away = (n - workers) / root
            now = _read(two, _FOLLOWED + away * second)
            before = _read(one, _FOLLOWED // 2 + away * first)
            out.append(max(now + farther * (now - before), 0.0))
        return out

    idle = lead_on(_idle(half, first), _idle(few, second))
    none = lead_on(_none_idle(half), _none_idle(few))
    wait, square, others, squares = (
        lead_on([x * first**power for x in one], [x * second**power for x in two])
        for one, two, power in (
            (half.wait, few.wait, 1),
            (half.square, few.square, 1),
            (half.others, few.others, -1),
            (half.others_square, few.others_square, -1),
        )
    )
    busy = [min(n, workers) - min(x * root, max(n - 1, 0)) for n, x in enumerate(idle)]
    full = [
        (1 + min(n, workers) - b) ** -x if n >= workers else 0.0
        for n, (b, x) in enumerate(zip(busy, none, strict=True))
    ]
    return Batches(
        tuple(busy), tuple(full), tuple(x / root for x in wait), tuple(x / root for x in square),
        tuple(x * root for x in others), tuple(x * root for x in squares),
    )  # fmt: skip


def _read(values: Sequence[float], place: float) -> float:
    """Return the value at a place between two numbers of messages."""
    place = min(max(place, 0.0), len(values) - 1.0)
    low = int(place)
    high = values[min(low + 1, len(values) - 1)]
    return values[low] + (place - low) * (high - values[low])


def _idle(found: Batches, root: float) -> list[float]:
    """Return the workers without work where there is some, over the root of their number."""
    workers = round(root * root)
    return [(min(n, workers) - x) / root for n, x in enumerate(found.busy)]


def _none_idle(found: Batches) -> list[float]:
    """Return ``a`` in the chance ``(1 + idle) ** -a`` that nobody is idle."""
    workers = round(found.busy[-1])
    out = []
    for n, (busy, full) in enumerate(zip(found.busy, found.full, strict=True)):
        idle = min(n, workers) - busy
        out.append(-math.log(full) / math.log1p(idle) if full > 0 and idle > 1e-6 else 1.0)
    return out
