"""How long requests queue at one of several instances, by how they are handed out.

At random (:mod:`stackweight.timeline.queueing`) each instance is a queue of its own. A balancer
that looks at what the instances do, or that goes round, makes the queues shorter:

- ``least_requests``: all instances together are close to one line for all their servers, and at a
  high load no better (Nelson and Philips, 1989). A line that is ``n`` instances wide grows by one
  request each with the chance ``use ** n``, which gives the fall of the queue at one of them
  (Gupta, Harchol-Balter, Sigman and Whitt, 2007). Queues that are uneven for a while leave
  servers idle, so a request finds an idle one a little more often than in one line;
- ``two_choices``: with many instances the share of those with ``k`` or more requests is the
  fixed point of Vvedenskaya, Dobrushin and Karpelevich (1996) and Mitzenmacher (1996). With few
  of them, a common line forms as well;
- ``two_draws``: Envoy draws each of the two from all instances (``unweightedHostPickNChoices`` in
  its source), so one of ``n`` requests has no choice;
- ``round_robin``: each instance gets every ``n``-th request of a balancer, which are more even
  gaps (:func:`regular`).

A balancer that runs on several nodes knows only the requests of its own. How much is lost by that,
and by how much a wait gets rarer than in one line, was fitted to simulated queues, which
``tests/support/dispatch_simulator.py`` can repeat. The average doesn't depend on how the work
varies when it shares a CPU (Gupta et al.); in a line it is scaled as everywhere else.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Final, NamedTuple

from stackweight.timeline.dispatch import LOOKING, Algorithm

__all__ = [
    "SAME",
    "Compared",
    "Hand",
    "Regular",
    "compared",
    "of_servers",
    "picked",
    "regular",
    "turned",
    "turns_until",
]

_STEPS: Final = 40
"""Parts the use is divided into; between them the result is interpolated."""
_FINE: Final = 2000
"""And the parts for which the interpolated result is kept."""
_FULL: Final = 0.999
_LIKE_ONE: Final = 96
"""Requests of all instances that are followed one by one; more go in blocks."""
_BLOCKS: Final = 8
_NOTHING: Final = 1e-300
_TINY: Final = 1e-100
_MOST_SERVERS: Final = 64
_SATURATED: Final = 0.995


@dataclass(frozen=True, slots=True)
class Hand:
    """How requests reach a number of alike instances.

    Attributes:
        algorithm: What picks the instance.
        instances: How many there are.
        balancers: Nodes that pick, each on its own.
        picked: The share of the requests that an instance is picked for; the others go where the
            client was before.
        turns: How many requests go to all of them until one gets its next, where they don't get
            alike shares; 0 for as many as there are instances.
    """

    algorithm: Algorithm
    instances: float
    balancers: int = 1
    picked: float = 1.0
    turns: float = 0.0

    @property
    def looks(self) -> bool:
        """Whether it looks at what the instances do, and there is a choice."""
        return self.algorithm in LOOKING and self.instances > 1

    def drawn(self) -> Hand:
        """Return the same with two different instances to choose from.

        With each of the two drawn from all, both are the same one in one of ``instances`` cases;
        the request is then handed out at random.
        """
        if self.algorithm != "two_draws":
            return self
        different = self.picked * (1 - 1 / self.instances)
        return replace(self, algorithm="two_choices", picked=different)


class Compared(NamedTuple):
    """A queue against that of an instance which gets its requests at random.

    Attributes:
        waiting: Requests before the servers, over those of the other.
        inside: Requests at the servers, over those of the other.
        chance: The chance of finding every server taken, over that of the other.
        scv: How much the wait of those that wait varies; 1 for an exponential time.
    """

    waiting: float
    inside: float
    chance: float
    scv: float


SAME: Final = Compared(1.0, 1.0, 1.0, 1.0)


class Regular(NamedTuple):
    """A queue whose arrivals come more evenly than at random.

    Attributes:
        waiting: Requests before the servers, over ``(Ca² + 1) / 2`` times those of random arrivals.
        chance: The chance of waiting, over that with random arrivals.
    """

    waiting: float
    chance: float


_RANDOM: Final = Regular(1.0, 1.0)


@lru_cache(maxsize=256)
def of_servers(servers: int) -> tuple[float, ...]:
    """Return the rates of 1, 2, ... requests at ``servers`` servers, as shares of the most."""
    fewer = min(max(servers, 1), _MOST_SERVERS)
    return tuple((k + 1) / fewer for k in range(fewer))


@lru_cache(maxsize=4096)
def _shape(rates: tuple[float, ...]) -> tuple[float, ...]:
    """Return rates as shares of the last, rounded so nearly equal ones give one result."""
    return (*(round(r / rates[-1], 3) or 0.0005 for r in rates[:-1]), 1.0)


def compared(rates: tuple[float, ...], hand: Hand, use: float) -> Compared:
    """Compare the queue at one instance with that of random arrivals.

    Args:
        rates: Requests a second it finishes with 1, 2, ... requests inside; with more the last.
        hand: How requests are handed out.
        use: The share of the last rate that comes.
    """
    if not hand.looks or use <= 0:
        return SAME
    return _at_use(rates, hand.drawn(), round(min(use, 1.0) * _FINE))


@lru_cache(maxsize=65536)
def _at_use(rates: tuple[float, ...], hand: Hand, fine: int) -> Compared:
    shape = _shape(rates)
    place = fine * _STEPS / _FINE
    low = min(int(place), _STEPS - 1)
    part = place - low
    found = _between_counts(shape, hand, max(low, 1))
    if part >= 1e-9 and low > 0:
        found = _mixed(found, _between_counts(shape, hand, low + 1), part)
    if hand.picked >= 1:
        return found
    if hand.picked <= 0:
        return SAME
    left = _unhelped(shape, max(low, 1), round(hand.picked, 2), max(round(hand.instances), 2))
    longer = found.waiting + left * (1 - found.waiting)
    # The other figures are as far on the way as the line is, on the scale that fits them.
    gain = -math.log(max(found.waiting, _NOTHING))
    return _mixed(SAME, found, -math.log(longer) / gain if gain > 1e-9 else hand.picked)


@lru_cache(maxsize=4096)
def _unhelped(shape: tuple[float, ...], step: int, part: float, count: int) -> float:
    """Return what is left of a choice's gain when only ``part`` of the requests has it.

    0 is a line as if all had it and 1 as if nobody had. It is less than the others' part: whoever
    picks the shorter line leaves the longer ones to those that don't, and no line grows long.

    With very many instances it is taken from the lines where the picking share has the better of
    two (Mitzenmacher, 1996). With two of them the difference between the lines goes back by itself
    as fast as ``part`` of the requests come, and grows to ``1 / (1 - use)`` when nobody picks. The
    formula was compared with the exact chain of two lines, which it meets within 1% of the line.
    Between them it goes by the share of the instances that are one of two.
    """
    use = min(step / _STEPS, _FULL)
    two = (1 - part) * (1 - use)
    two /= two + part * (1 + 0.7 * use * (1 - use))
    if count <= 2:
        return two
    none, some, every = (_line(shape, use, x) for x in (0.0, part, 1.0))
    many = min(max((some - every) / (none - every), 0.0), 1.0) if none > every else 0.0
    return many + (two - many) * 2 / count


def _line(shape: tuple[float, ...], use: float, part: float) -> float:
    """Return the requests before the servers of an instance, with very many instances."""
    share = _fixed_point(shape, use, part)[-1]
    if part <= 0:
        return share * use / (1 - use)
    total = 0.0
    for _ in range(4000):
        share *= use * (1 - part + part * share)
        total += share
        if share < 1e-9 * total:
            break
    return total


def _mixed(first: Compared, second: Compared, part: float) -> Compared:
    """Return what is between two results; chances differ by orders of magnitude."""
    waiting, inside, chance = (
        math.exp((1 - part) * math.log(max(a, _NOTHING)) + part * math.log(max(b, _NOTHING)))
        for a, b in zip(first[:3], second[:3], strict=True)
    )
    return Compared(waiting, inside, chance, first.scv + part * (second.scv - first.scv))


def _between_counts(shape: tuple[float, ...], hand: Hand, step: int) -> Compared:
    """Return the result for a number of instances that need not be whole."""
    whole = math.floor(hand.instances)
    if whole >= 2 * _BLOCKS:
        whole = round(hand.instances)
    part = hand.instances - whole
    found = _at(shape, hand.algorithm, whole, hand.balancers, step) if whole > 1 else SAME
    if part < 1e-6 or whole >= 2 * _BLOCKS:
        return found
    return _mixed(found, _at(shape, hand.algorithm, whole + 1, hand.balancers, step), part)


@lru_cache(maxsize=16384)
def _at(shape: tuple[float, ...], algorithm: Algorithm, count: int, balancers: int, step: int,
        ) -> Compared:  # fmt: skip
    use = min(step / _STEPS, _FULL)
    places = len(shape)
    alone = _alone(shape, use)
    line = _one_line(shape, use, count)
    filled = next(k for k, rate in enumerate(shape, start=1) if rate >= _SATURATED)
    servers = max(1 / shape[0], 1.0)
    rarer = line[filled] ** _rarer(count, servers, use)
    seen = [p * (rarer if k >= filled else p ** _rarer(count, servers, use))
            for k, p in enumerate(line)]  # fmt: skip
    beyond = seen[places] / (1 - use**count)
    fall = use**count
    deeper = 2 * seen[places] / (1 - fall) ** 2
    if algorithm == "two_choices" and count > 2:
        seen, beyond, deeper = _two(shape, use, line, count)
    # A single line for all servers is the best there is (Kingman, 1961).
    least = line[places] / (count * (1 - use))
    if beyond < least:
        beyond, deeper = least, 2 * least * least / max(seen[places], _NOTHING)
    if balancers > 1:
        seen, beyond, deeper = _by_several(
            seen, beyond, alone, use, count, balancers, servers, filled, algorithm
        )
    # As many requests go from fewer than ``k`` to more as come back.
    inside = sum((seen[k] - seen[k + 1]) * use * (k + 1) / shape[k] for k in range(places))
    inside += places * use * seen[places]
    other = sum((alone[k] - alone[k + 1]) * use * (k + 1) / shape[k] for k in range(places))
    other += places * use * alone[places]
    chance = seen[places]
    scv = deeper * chance / (beyond * beyond) - 1 if beyond > _TINY else 1.0
    return Compared(
        min(beyond * (1 - use) / max(alone[places], _NOTHING), 1.0),
        min(inside / max(other, _NOTHING), 1.0),
        min(chance / max(alone[places], _NOTHING), 1.0),
        min(max(scv, 0.05), 4.0),
    )


def _alone(shape: tuple[float, ...], use: float) -> list[float]:
    """Return the chance of ``k`` or more requests at an instance with random arrivals."""
    weights = [1.0]
    for rate in shape:
        weights.append(weights[-1] * use / rate)
    weights[-1] /= 1 - use
    return _tails(weights)


def _tails(weights: Sequence[float]) -> list[float]:
    out, total = [], 0.0
    for weight in reversed(weights):
        total += weight
        out.append(total)
    return [max(x / total, _NOTHING) for x in reversed(out)]


def _one_line(shape: tuple[float, ...], use: float, count: int) -> list[float]:
    """Return the chance of ``k`` or more requests for each instance when all share one line."""
    levels = [1.0]  # the weight of all numbers from one level up to the next
    weight = 1.0
    before = 0.0
    for k, rate in enumerate(shape):
        level = 0.0
        done = 0
        block = 1 if count * k < _LIKE_ONE else max(count // _BLOCKS, 1)
        while done < count:
            size = min(block, count - done)
            here = before + (rate - before) * (done + (size + 1) / 2) / count
            ratio = use / here
            if size == 1:
                weight *= ratio
                level += weight
            else:
                last = weight * ratio**size
                level += (
                    size * weight if abs(ratio - 1) < 1e-9
                    else ratio * (last - weight) / (ratio - 1)
                )  # fmt: skip
                weight = last
            done += size
            if done == count:  # the last of them belongs to the next level
                level -= weight
        levels[k] += level
        levels.append(weight)
        before = rate
        if weight > 1e200:
            levels = [x / 1e200 for x in levels]
            weight /= 1e200
    levels[-1] = weight / (1 - use)
    return _tails(levels)


def _rarer(count: int, servers: float, use: float) -> float:
    """Return the power by which a wait is rarer than in one line, less 1.

    It grows with the root of the number of instances until some are idle nearly always.
    """
    grows = 0.14 * math.sqrt(count - 1)
    most = 0.075 / (1 - use)
    return float(grows * most / math.hypot(grows, most) / servers**0.25)


def _two(
    shape: tuple[float, ...], use: float, line: Sequence[float], count: int
) -> tuple[list[float], float, float]:
    """Return what an arrival meets that picks the better of two instances.

    Returns:
        The chance of ``k`` or more requests at the one it joins, and with every server taken the
        average number of places in the line and the square of it plus itself.
    """
    places = len(shape)
    many = _fixed_point(shape, use)
    seen = [share * share for share in many]
    joint = [1 - (1 - a) * (1 - b * (0.5 if k <= places else 1.0))
             for k, (a, b) in enumerate(zip(seen, line, strict=True))]  # fmt: skip
    beyond = joint[places]
    deeper = 2 * joint[places]
    tail, share, fall = line[places], many[places], use**count
    for n in range(2, 4000):
        share = use * share * share
        tail *= fall
        each = 1 - (1 - share * share) * (1 - tail)
        beyond += each
        deeper += 2 * n * each
        if each < 1e-9 * beyond:
            break
    return joint, beyond, deeper


@lru_cache(maxsize=4096)
def _fixed_point(shape: tuple[float, ...], use: float, part: float = 1.0) -> tuple[float, ...]:
    """Return the share of instances with ``k`` or more requests, for very many of them.

    ``part`` of the requests go to the better of two instances, the others to any.
    """
    if part <= 0:
        return tuple(_alone(shape, use))

    def down(last: float) -> list[float]:
        shares = [last]
        above = use * last * (1 - part + part * last)  # with one more request than there are places
        flow = above
        for rate in reversed(shape):
            flow += rate * (shares[-1] - above)
            above = shares[-1]
            root = math.sqrt((1 - part) ** 2 + 4 * part * flow / use)
            shares.append(2 * flow / use / (1 - part + root))
            if shares[-1] > 1e6:
                break
        return shares

    low, high = -700.0, 0.0
    for _ in range(60):
        middle = (low + high) / 2
        if down(math.exp(middle))[-1] > 1:
            high = middle
        else:
            low = middle
        if high - low < 1e-6:
            break
    found = down(math.exp(low))
    return tuple(min(x, 1.0) for x in reversed(found))


def _by_several(
    seen: list[float],
    beyond: float,
    alone: Sequence[float],
    use: float,
    count: int,
    balancers: int,
    servers: float,
    filled: int,
    algorithm: Algorithm,
) -> tuple[list[float], float, float]:
    """Return what is left of a choice when each of several balancers sees its own requests."""
    others = 0.3 * (balancers - 1)
    slack = others * (1 - use) / use
    if algorithm == "two_choices":
        blind = others
    else:
        slack /= math.sqrt(servers)
        blind = others * math.sqrt(count - 1) / servers**0.9
    longer, rarer = slack / (1 + slack), blind / (1 + blind)
    places = len(alone) - 1
    out = [a + (b - a) * (rarer if k <= filled else longer)
           for k, (a, b) in enumerate(zip(seen, alone, strict=True))]  # fmt: skip
    out = [min(out[: k + 1]) for k in range(places + 1)]
    beyond += (alone[places] / (1 - use) - beyond) * longer
    beyond = max(beyond, out[places])
    return out, beyond, 2 * beyond * beyond / max(out[places], _NOTHING)


def _found_busy(gaps: float, use: float) -> float:
    """Return the chance that an arrival meets a busy server, one server and even gaps.

    It is the root of ``x = A(1 - x)`` with the transform ``A`` of gamma distributed gaps, exact
    for Erlang ones (Kendall, 1953).
    """
    low, high = 0.0, 1.0 - 1e-9
    power = -1 / max(gaps, 1e-3)
    for _ in range(40):
        middle = (low + high) / 2
        if (1 - (1 - middle) / use / power) ** power > middle:
            low = middle
        else:
            high = middle
    return low


def regular(gaps: float, spread: float, servers: int, use: float, *, shared: bool) -> Regular:
    """Return the queue for gaps that are more even than random ones.

    Exact for one server and exponential work. For other work it is scaled as Krämer and
    Langenbach-Belz (1976) do; the power for several servers was fitted to simulated queues.

    Args:
        gaps: Squared coefficient of variation of the gaps between arrivals, under 1.
        spread: The same of the work.
        servers: The servers of an instance.
        use: The share of them in use.
        shared: Whether they share the requests, which feels the spread half as much.
    """
    if gaps >= 1 or use <= 0:
        return _RANDOM
    fine = round(min(use, _FULL) * 1000) or 1
    return _regular(round(gaps, 3), round(spread, 2), servers, fine, shared)


@lru_cache(maxsize=65536)
def _regular(gaps: float, spread: float, servers: int, fine: int, shared: bool) -> Regular:
    use = fine / 1000
    found = _found_busy(gaps, use)
    chance = (found / use) ** (servers**0.4)
    waiting = chance * (1 - use) / (1 - found) / ((gaps + 1) / 2)
    uneven = (1 - gaps) ** 2 * (1 / (gaps + 1) - 1 / max(gaps + spread, 1e-6))
    steadier = math.exp(min(2 * (1 - use) / (3 * use) * uneven, 1.0) * (0.5 if shared else 1.0))
    return Regular(waiting * steadier, min(chance, 1.0))


def picked(rate: float, clients: float, stays: float) -> float:
    """Return the share of the requests that an instance is picked for when clients stay.

    That is the first request of each stay. With one request a stay nobody really stays.

    Args:
        rate: Requests a second.
        clients: Clients there are at once; 0 when that isn't known, and then each has many.
        stays: Seconds a client stays with its instance; 0 for every request on its own.
    """
    if stays <= 0:
        return 1.0
    if clients <= 0 or rate <= 0:
        return 0.0
    each = rate * stays / clients
    return -math.expm1(-each) / each


def turns_until(share: float) -> float:
    """Return how many turns an instance waits that gets this share of a balancer's requests.

    With a share of 2/3 that is one turn and two turns by turns, which is less even than 1.5 random
    gaps would be. The number returned gives that variance.
    """
    if share <= 0:
        return math.inf
    part = 1 / share - math.floor(1 / share)
    return 1 / (share + part * (1 - part) * share * share)


def turned(balancers: int, use: float) -> float:
    """Return how much of the evenness of going round is left with several balancers."""
    return 1 / (1 + 0.11 * (balancers - 1) * math.sqrt(max(1 - use, 0.0)))
