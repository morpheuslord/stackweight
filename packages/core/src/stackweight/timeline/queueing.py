"""Waiting time at a resource that several requests share.

A resource with ``servers`` identical servers (the CPUs of a machine, the workers of a
process) and random arrivals makes requests wait well before it is full. For exponential
service times that is the M/M/c queue, whose chance of waiting is Erlang's C formula
(:func:`erlang_c`). For other spreads the wait is scaled by ``(Ca² + Cs²) / 2``, where ``Ca``
and ``Cs`` are the coefficients of variation of the gaps between arrivals and of the service
time (Allen and Cunneen's approximation, exact for M/M/c and for M/G/1).

Three orders of service are modelled:

- ``in_order``: first come, first served (a worker pool, a connection pool, a queue). Everyone
  waits the same time on average, however short their own work is;
- ``shared``: the CPU is shared by every request in progress, as an operating system does it.
  A request is slowed in proportion to its own work, and the average does not depend on the
  spread of the service times. How much it varies is in :mod:`stackweight.timeline.sharing`;
- ``sliced``: a container with a CPU limit, which runs at full speed and then stands still
  (:mod:`stackweight.timeline.sliced`).

When demand passes capacity there is no steady state. :func:`settle` steps the number of
requests in the system through time with the pointwise stationary fluid flow approximation
(Wang, Tipper and Banerjee, 1996): the queue moves towards the steady state of the current
load and grows without limit when the load stays above capacity.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise
from operator import mul
from typing import Final, Literal, NamedTuple

from stackweight.timeline.batches import batches
from stackweight.timeline.growing import idles, reaches, spread_out, wobbles, wobbles_within
from stackweight.timeline.handed import SAME, Compared, Hand, Regular, compared
from stackweight.timeline.uneven import finished

__all__ = [
    "Moved",
    "Order",
    "Rest",
    "Wait",
    "Workers",
    "crowd_behind",
    "departing",
    "erlang_b",
    "erlang_c",
    "in_system",
    "merged",
    "queue_wait",
    "settle",
    "wait_scv",
]

type Order = Literal["in_order", "shared", "sliced"]

_GRID: Final = 2000
"""Utilisation steps the cached formulas are rounded to."""
_NEARLY_FULL: Final = 1.0 - 1e-9
_SETTLES: Final = 0.99
"""From this utilisation on a queue takes so long to settle that it is taken as growing."""
_CROWDED: Final = 0.05
"""A queue that is shorter than this part of its room hardly ever fills it."""
_REMEMBERS: Final = 0.3
"""The time over which a queue remembers its arrivals, in units of its own settling time."""


@dataclass(frozen=True, slots=True)
class Wait:
    """How long an arrival waits: not at all, or an exponential time.

    Attributes:
        chance: The chance of waiting.
        mean_if_waiting: The average wait of those that wait.
    """

    chance: float
    mean_if_waiting: float

    @property
    def mean(self) -> float:
        """The average wait of everyone."""
        return self.chance * self.mean_if_waiting

    @property
    def variance(self) -> float:
        """The variance of everyone's wait."""
        m = self.mean_if_waiting
        return 2 * self.chance * m * m - (self.chance * m) ** 2


NO_WAIT: Final = Wait(0.0, 0.0)


def erlang_b(servers: int, offered: float) -> float:
    """Return the chance that all ``servers`` are busy when nobody waits (Erlang's B).

    Args:
        servers: Number of servers, at least 1.
        offered: Work offered, in servers kept busy (arrival rate times service time).
    """
    blocked = 1.0
    for n in range(1, servers + 1):
        blocked = offered * blocked / (n + offered * blocked)
    return blocked


@lru_cache(maxsize=65536)
def _erlang_c(servers: int, step: int) -> float:
    use = step / _GRID
    blocked = erlang_b(servers, use * servers)
    return blocked / (1 - use * (1 - blocked))


def erlang_c(servers: int, utilisation: float) -> float:
    """Return the chance that an arrival has to wait in an M/M/c queue (Erlang's C).

    Args:
        servers: Number of servers, at least 1.
        utilisation: Share of the servers in use, 0 to 1. Values at or above 1 give 1.

    Returns:
        The chance, interpolated between utilisations 0.0005 apart.
    """
    if utilisation <= 0:
        return 0.0
    if utilisation >= 1:
        return 1.0
    scaled = utilisation * _GRID
    low = int(scaled)
    share = scaled - low
    first = _erlang_c(servers, low) if low else 0.0
    if not share:
        return first
    second = _erlang_c(servers, low + 1) if low + 1 < _GRID else 1.0
    return first + (second - first) * share


def queue_wait(
    servers: int,
    service: float,
    utilisation: float,
    arrival_scv: float = 1.0,
    service_scv: float = 1.0,
) -> Wait:
    """Return the wait before service, first come, first served.

    Args:
        servers: Number of servers.
        service: Average service time, in any unit; the wait is in the same unit.
        utilisation: Share of the servers in use, below 1.
        arrival_scv: Squared coefficient of variation of the gaps between arrivals.
        service_scv: Squared coefficient of variation of the service time.

    Raises:
        ValueError: When ``utilisation`` is 1 or more: there is no steady state.
    """
    if utilisation >= 1:
        msg = "a queue at or above 100% has no steady state"
        raise ValueError(msg)
    if utilisation <= 0 or service <= 0:
        return NO_WAIT
    spread = (arrival_scv + service_scv) / 2
    slack = servers * (1 - utilisation)
    return Wait(erlang_c(servers, utilisation), service * spread / slack)


def wait_scv(utilisation: float, service_scv: float) -> float:
    """Return how much the wait of those that wait varies, first come, first served.

    It is 1 (an exponential wait) for exponential work. Uneven work makes long waits likelier
    and short ones too. This is Whitt's formula for the G/G/m queue (1993), with the third
    moment of a gamma distribution.

    Args:
        utilisation: Share of the servers in use.
        service_scv: Squared coefficient of variation of the service time.
    """
    use = min(max(utilisation, 0.0), 1.0)
    return 2 * use - 1 + 4 * (1 - use) * (1 + 2 * service_scv) / (3 * (1 + service_scv))


def departing(
    servers: int, utilisation: float, arrival_scv: float, service_scv: float, following: float
) -> float:
    """Return how uneven the requests that leave a queue look to the next one.

    Close together, the gaps behind a busy queue are its own service times. Over a longer time
    as many leave as have come, so what the next queue sees depends on how far back it
    remembers: the busier it is, the more the arrivals of the first queue count again. How the
    two mix is Whitt and You's limit for the departures of a GI/GI/1 queue (2018); the time that
    counts was fitted to simulated queues in a row.

    Args:
        servers: Number of servers of the queue they leave.
        utilisation: Share of them in use.
        arrival_scv: Squared coefficient of variation of the gaps between its arrivals.
        service_scv: The same of its service time; 1 for work that shares a CPU, whose
            departures are as random as its arrivals.
        following: Share of the servers in use at the next queue.
    """
    use = min(max(utilisation, 1e-3), 0.999)
    slack = (1 - use) / max(1 - following, 1e-3)
    time = _REMEMBERS * slack * slack / use
    come = _as_arrived(time)
    own = 1 + (service_scv - 1) / math.sqrt(servers)
    return come * arrival_scv + (1 - come) * own


def _as_arrived(time: float) -> float:
    """Return how much of the variation over ``time`` is that of the arrivals, 0 to 1."""
    if time > 50:
        return 1 - 1 / time
    if time < 1e-4:
        return 0.0
    root = math.sqrt(time)
    within = math.erf(root / math.sqrt(2))
    density = math.exp(-time / 2) / math.sqrt(2 * math.pi)
    square = time * time
    whole = (square + 2 * time - 1) * within + 2 * root * density * (1 + time) - square
    return min(max(whole / (2 * time), 0.0), 1.0)


def merged(streams: Sequence[tuple[float, float, float]], utilisation: float) -> float:
    """Return how uneven arrivals are when several streams come together.

    Many streams look random (Poisson) however regular each is, except to a queue that is so
    busy that it remembers the whole stream (Whitt, 1983).

    Args:
        streams: Rate, squared coefficient of variation and number of equal sources of each.
        utilisation: Share of the servers in use where they meet.
    """
    total = sum(rate for rate, _, _ in streams)
    if total <= 0:
        return 1.0
    alike = sum((rate / total) ** 2 / sources for rate, _, sources in streams)
    idle = 1 - min(max(utilisation, 0.0), 1.0)
    weight = 1 / (1 + 4 * idle * idle * (1 / alike - 1))
    average = sum(rate * scv for rate, scv, _ in streams) / total
    return weight * average + 1 - weight


def in_system(servers: int, utilisation: float, spread: float = 1.0) -> float:
    """Return the average number of requests waiting or in service.

    Args:
        servers: Number of servers.
        utilisation: Share of the servers in use, below 1.
        spread: ``(Ca² + Cs²) / 2``.
    """
    use = min(utilisation, _NEARLY_FULL)
    if use <= 0:
        return 0.0
    return servers * use + erlang_c(servers, use) * use / (1 - use) * spread


class Moved(NamedTuple):
    """A queue after one step.

    Attributes:
        present: Requests in the system at the end.
        use: Share of the servers in use over the step.
        refused: Requests refused a second.
        wobble: How much its length is chance: the standard deviation over the average. The rest
            is there for sure. None for a queue that is as long as its load makes it.
    """

    present: float
    use: float
    refused: float = 0.0
    wobble: float | None = None


def _crossing(over: Callable[[float], float]) -> tuple[float, float]:
    """Return two uses very close to each other where a rising function goes through zero.

    A queue is about as long as ``1 / (1 - use)``, so the function is nearly straight over that.
    Each new point comes from a curve through the last three where that is safe to do, else from
    the middle by magnitude (the method of Chandrupatla).
    """
    new, other = 1 / (1 - _NEARLY_FULL), 1.0
    at_new, at_other = over(_NEARLY_FULL), over(0.0)
    if at_other > 0 or at_new <= 0:
        found = 0.0 if at_other > 0 else _NEARLY_FULL
        return found, found
    last, at_last = other, at_other
    part = -1.0
    for _ in range(80):
        point = math.sqrt(new * other) if part < 0 else new + part * (other - new)
        value = over(1 - 1 / point)
        if (value > 0) == (at_new > 0):
            last, at_last = new, at_new
        else:
            last, at_last, other, at_other = other, at_other, new, at_new
        new, at_new = point, value
        apart = abs(other - new)
        if apart < 1e-7 * min(new, other):
            break
        least = 0.4e-7 * min(new, other) / apart
        part = -1.0
        if at_last in (at_other, at_new):  # as long as it gets
            continue
        # Where the newest lies between the other two, and what the function is there.
        x, y = (new - other) / (last - other), (at_new - at_other) / (at_last - at_other)
        if 1 - math.sqrt(max(1 - x, 0.0)) < y < math.sqrt(max(x, 0.0)):
            part = at_new / (at_other - at_new) * at_last / (at_other - at_last)
            part += ((last - new) / (other - new) * at_new / (at_last - at_new)
                     * at_other / (at_last - at_other))  # fmt: skip
            part = min(max(part, least), 1 - least)
    low, high = min(new, other), max(new, other)
    return 1 - 1 / low, 1 - 1 / high


def settle(
    level: Callable[[float], float],
    present: float,
    arriving: float,
    full_rate: float,
    step: float,
    room: float = math.inf,
    wobbled: float = 0.0,
) -> Moved:
    """Move the number of requests in the system over one time step.

    Solves ``L' = L + step * (arriving - refused - full_rate * busy)`` for the length at the
    end: an implicit step, stable for any length, that lands on the steady state when the queue
    settles faster than the step. A queue that still grows idles less than a settled one of the
    same length, and one that is nearly full refuses some of what comes
    (:mod:`stackweight.timeline.growing`).

    Args:
        level: The steady number in the system at a utilisation (:func:`in_system`).
        present: Requests in the system when the step starts.
        arriving: Requests arriving per second.
        full_rate: Requests per second finished when all servers are busy.
        step: Length of the step in seconds.
        room: The most requests the system holds.
        wobbled: How much of the queue was chance when the step started (:class:`Moved`).
    """
    if full_rate <= 0:
        there = present + step * arriving
        return Moved(min(there, room), 1.0, max(there - room, 0.0) / step)
    total = present + step * arriving
    if total <= 0:
        return Moved(0.0, 0.0)
    demanded = arriving / full_rate
    settled = level(demanded) if demanded < _SETTLES else math.inf
    # How much the queue wobbles, from its length close to full: v = 2 * slack * length.
    varies = 2 * (1 - _SETTLES) * level(_SETTLES) * full_rate
    limited = room < math.inf
    at_rest = 0.0  # how steeply the lengths fall off then, from 0 to the room
    if limited and settled < math.inf:
        at_rest = room / max(settled, 1e-12)
    elif limited:
        at_rest = 2 * (full_rate - arriving) * room / varies

    def drift(there: float) -> float:
        if demanded < _SETTLES:
            return -there / settled / 2 if settled > 0 else -0.5
        return (arriving - full_rate) * there / varies

    def moved(use: float) -> tuple[float, float, float]:
        """Return the length at a use, and what leaves and is refused meanwhile."""
        there = min(level(use), room * (1 - 1e-6)) if limited else level(use)
        slower = idles(drift(there))
        lost, idle = 0.0, 1 - use
        if limited and there > _CROWDED * room:
            bottom, top = spread_out(there, room)
            felt = reaches(there, at_rest, room, drift(there))
            slower += felt * (bottom - slower)
            lost = felt * varies / 2 * top
        idle = slower * idle / (1 - idle * (1 - slower)) if idle < 1 else 1.0
        return there, 1 - idle, min(lost, arriving)

    def over(use: float) -> float:
        """Return what would have been there and finished at a use, beyond what there was."""
        there, busy, lost = moved(use)
        return there + step * (full_rate * busy + lost) - total

    low, high = _crossing(over)
    if limited:
        # Close to its limit a queue refuses a lot more for being a little longer. What the search
        # leaves over goes into the queue as far as it reaches, and only the rest is refused.
        there, busy, lost = moved(low)
        longer = moved(high)[0]
        left = max(total - there - step * (full_rate * busy + lost), 0.0)
        joins = min(left, max(min(longer, room) - there, 0.0))
        there += joins
        lost += (left - joins) / step
    else:
        there, busy, lost = moved((low + high) / 2)
        if busy >= 0.999:  # what is left of a long step is all rounding below that
            there = max(0.0, total - step * full_rate * busy)
    if there > settled:
        # A queue that shrinks: how much it varies is known from how it came to be. Its mean square
        # grows by the variance of what comes and goes, and falls with the drift.
        square = present * present * (1 + wobbled * wobbled)
        square += step * ((arriving - full_rate) * (present + there) + varies)
        chance = math.sqrt(max(square / (there * there) - 1, 0.0))
        if limited and there > _CROWDED * room:
            chance = min(chance, wobbles_within(min(there, room), room))
        return Moved(there, busy, lost, min(max(chance, settled / there), 1.0))
    wobble = wobbles(drift(there))
    if limited and there > _CROWDED * room:
        wobble = min(wobble, wobbles_within(min(there, room), room))
    return Moved(there, busy, lost, wobble)


type Server = tuple[int, float]
"""One station inside a closed network: its servers, and the time a request needs there."""

_MOST_PLACES: Final = 256
_MOST_TOGETHER: Final = 96
"""Requests of a whole group that are followed one by one; beyond, a queue grows evenly."""
_CORRECTED_AT: Final = (1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256)


def _own_weights(
    places: int, servers: int, time: float, others: float = 0.0, load: float = 0.0
) -> list[float]:
    """Return the weights of 0 to ``places`` requests at one station.

    Args:
        places: Most requests there.
        servers: The station's servers.
        time: What a request needs.
        others: Requests of someone else that are there on average whatever these do; the ones
            here get their part of the servers.
        load: The share of the servers that requests from outside need, which come at random.
    """
    own = [1.0]
    crowded = _crowding(servers, min(load, 0.98)) if load > 0 and servers <= 128 else ()
    beyond = 1 / (1 - min(load, 0.98)) if load > 0 else 1.0
    for j in range(1, places + 1):
        slower = crowded[j - 1] if j <= len(crowded) else beyond
        own.append(own[-1] * time / min(j, servers) * slower)
    if others > 0:
        part = 1.0
        for j in range(1, places + 1):
            part *= (j + others) * min(j, servers) / (j * min(j + others, servers))
            own[j] *= part
    return own


@lru_cache(maxsize=1024)
def _crowding(servers: int, load: float) -> tuple[float, ...]:
    """Return how much random work of others slows the 1st, 2nd ... request at a shared station.

    With several kinds of requests the station has a product form (Baskett, Chandy, Muntz and
    Palacios, 1975): ``j`` of one kind and ``k`` of another have the weight
    ``(j + k)! / (j! k!) * a ** j * b ** k / prod(min(i, servers))``. The sum over ``k`` for ``j``
    over that for ``j - 1`` is the answer; with every server busy it is ``1 / (1 - load)``.
    """
    offered = load * servers
    sums: list[float] = []
    for j in range(servers):
        total = term = 1.0
        k = 0
        while term > 1e-12 * total:
            k += 1
            term *= (j + k) / k * offered / min(j + k, servers)
            total += term
        sums.append(total)
    sums.append((1 - load) ** -(servers + 1))
    return tuple(b / a for a, b in pairwise(sums))


def _with_station(weights: list[float], own: list[float]) -> list[float]:
    turned = own[::-1]
    size = len(own)
    return [sum(map(mul, weights[: k + 1], turned[size - k - 1 :])) for k in range(size)]


def _unit(places: int, stations: Sequence[Server], waiting: float) -> float:
    """Return a unit of time in which the weights are neither too large nor too small for a float.

    With 200 places and requests that mostly wait, the weights are ``1 / 200!`` in units of a whole
    request. In units of the time between two that finish with every place taken they are not.
    """
    slowest = max((time / servers for servers, time in stations), default=0.0)
    return max(slowest, (waiting + sum(t for _, t in stations)) / places)


def _delay_weights(places: int, waiting: float) -> list[float]:
    weights = [1.0]
    for j in range(1, places + 1):
        weights.append(weights[-1] * waiting / j)
    return weights


@lru_cache(maxsize=4096)
def _throughputs(
    workers: int,
    stations: tuple[Server, ...],
    waiting: float,
    spread: float = 1.0,
    others: tuple[float, ...] = (),
    loads: tuple[float, ...] = (),
) -> tuple[float, ...]:
    """Return the requests finished per second with 1 to ``workers`` requests inside.

    Inside, a request alternates between stations (the CPU, a database) and plain waiting.
    That is a closed queueing network with a product form: the weight of ``j`` requests at a
    station is ``prod(time / min(i, servers))`` and of ``j`` waiting is ``waiting ** j / j!``.
    Buzen's convolution of these weights gives the rate for every number inside.

    Args:
        workers: Most requests inside.
        stations: The stations.
        waiting: Time spent on plain waiting.
        spread: Squared coefficient of variation of the time at the first station when it
            serves in order; 1 when it shares its servers.
        others: Requests of someone else that are at each station on average.
        loads: The share of each station that random requests from outside need.
    """
    scale = _unit(workers, stations, waiting)
    if scale <= 0:
        return tuple(1e12 for _ in range(workers))
    weights = _delay_weights(workers, waiting / scale)
    if spread != 1.0 and len(stations) + (waiting > 0) > 1:
        return _uneven_throughputs(workers, stations, waiting, spread, others, loads)
    for position, (servers, time) in enumerate(stations):
        there = others[position] if others else 0.0
        load = loads[position] if loads else 0.0
        if servers == 1 and there <= 0 and load <= 0:  # the common case needs no double loop
            ratio, running, mixed = time / scale, 0.0, []
            for value in weights:
                running = running * ratio + value
                mixed.append(running)
            weights = mixed
        else:
            weights = _with_station(
                weights, _own_weights(workers, servers, time / scale, there, load)
            )
    return tuple(
        weights[k - 1] / weights[k] / scale if weights[k] > 0 else 0.0
        for k in range(1, workers + 1)
    )


def _uneven_throughputs(
    workers: int,
    stations: tuple[Server, ...],
    waiting: float,
    spread: float,
    others: tuple[float, ...],
    loads: tuple[float, ...],
) -> tuple[float, ...]:
    """Return the rates when the work at the first station is not exponential."""
    (servers, time), *behind = stations
    returning = _throughputs(workers, tuple(behind), waiting, 1.0, others[1:], loads[1:])
    if loads and loads[0] > 0:  # in order, random work of others takes its share of the time
        time /= 1 - min(loads[0], 0.98)
    out: list[float] = []
    levels = [k for k in _CORRECTED_AT if k < workers] + [workers]
    before, last = 0, 0.0
    for k in levels:
        rate = finished(servers, time, spread, returning[:k])
        step = (rate - last) / (k - before)
        out += [last + step * (n + 1) for n in range(k - before)]
        before, last = k, rate
    return tuple(out)


@lru_cache(maxsize=2048)
def _queue_inside(
    places: int,
    stations: tuple[Server, ...],
    waiting: float,
    which: int,
    loads: tuple[float, ...],
) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """Return the rate and the requests at one station with 1 to ``places`` requests inside."""
    scale = _unit(places, stations, waiting)
    weights = _delay_weights(places, waiting / scale)
    for position, (servers, time) in enumerate(stations):
        if position != which:
            own = _own_weights(places, servers, time / scale, 0.0, loads[position])
            weights = _with_station(weights, own)
    servers, time = stations[which]
    own = _own_weights(places, servers, time / scale, 0.0, loads[which])
    counted = [j * w for j, w in enumerate(own)]
    whole, there = _with_station(weights, own), _with_station(weights, counted)
    rates = tuple(whole[k - 1] / whole[k] / scale for k in range(1, places + 1))
    return rates, tuple(there[k] / whole[k] for k in range(1, places + 1))


class _Crowd(NamedTuple):
    """What :meth:`Workers.at` finds for requests that come or are taken several at once.

    Attributes:
        present: Requests in all.
        inside: Requests at a worker that are being worked on.
        taken: The chance to wait.
        scv: How much the wait of those that wait varies.
        others: Others in the batch of a request, on average over the requests, and squared.
        waits: The average wait of a request, and squared, in units of the work on one.
    """

    present: float
    inside: float
    taken: float
    scv: float
    others: tuple[float, float] = (0.0, 0.0)
    waits: tuple[float, float] = (0.0, 0.0)


@lru_cache(maxsize=16384)
def _crowd(rates: tuple[float, ...], together: int, batch: int, step: int) -> _Crowd:
    """Return the state when ``together`` requests come, or ``batch`` are taken, at once.

    As many requests pass from ``n`` or fewer to more than ``n`` as the other way, so the chance
    of ``n`` follows from those before it: ``p(n) * rate(n) = groups * (p(n - 1) + ... + p(n -
    together))``. That is exact for exponential times.
    """
    places = len(rates)
    if batch > 1:
        busy = batches(places, batch).busy
        rates = _between(rates, busy)
    else:
        busy = tuple(float(n) for n in range(places + 1))
    followed = len(rates)
    use = min(step / _GRID, 1 - 0.5 / _GRID)
    groups = use * rates[-1] / together
    chances = [1.0]
    window = 1.0
    follow = followed + 6 * together
    for n in range(1, follow + 1):
        chance = groups * window / rates[min(n, followed) - 1]
        chances.append(chance)
        window += chance - (chances[n - together] if n >= together else 0.0)
    # From here on the chances fall by the same factor each time.
    ratio = min(chances[-1] / chances[-2], 1 - 1e-9) if chances[-2] > 0 else 0.0
    beyond = chances[-1] * ratio / (1 - ratio)
    total = math.fsum(chances) + beyond
    fall = 1 / (1 - ratio)
    whole = math.fsum(n * p for n, p in enumerate(chances)) + beyond * (follow + fall)
    inside = math.fsum(busy[min(n, followed)] * p for n, p in enumerate(chances))
    present, inside = whole / total, (inside + places * beyond) / total
    if batch > 1:
        return _crowd_in_batches(
            present, inside, [p / total for p in chances], ratio, places, together, batch
        )
    # Of the requests that come together the last ones wait, the first perhaps not.
    waits = math.fsum(
        p * min(max(n + together - places, 0), together) for n, p in enumerate(chances)
    )
    # The one with ``k`` places to wait for waits for k ends: (k + k^2) ends squared on average.
    first = second = 0.0
    for n, p in enumerate(chances):
        low, high = max(n - places, 0), n + together - places
        if high > 0:
            first += p * (_upto(high, 1) - _upto(low, 1))
            second += p * (_upto(high, 2) - _upto(low, 2))
    middle = follow - places + (together + 1) / 2
    first += beyond * together * (middle + fall)
    second += beyond * together * ((middle + fall) ** 2 + ratio * fall * fall + together**2 / 12)
    counted = waits + beyond * together
    scv = 1.0
    if first > 0:
        scv = max((second + first) * counted / (first * first) - 1, 0.05)
    return _Crowd(present, inside, (waits / together + beyond) / total, scv)


def _between(rates: tuple[float, ...], busy: Sequence[float]) -> tuple[float, ...]:
    """Return the rate with 1, 2, ... requests there, of which ``busy`` are worked on."""
    out = []
    for count in busy[1:]:
        low = min(int(count), len(rates) - 1)
        before = rates[low - 1] if low else 0.0
        out.append(before + (count - low) * (rates[low] - before))
    return tuple(out)


def _crowd_in_batches(
    present: float,
    inside: float,
    chances: list[float],
    ratio: float,
    places: int,
    together: int,
    batch: int,
) -> _Crowd:
    """Return the waits when workers take several requests at once and do them in turn."""
    found = batches(places, batch)
    last = len(found.full) - 1
    varies = found.square[last] - found.wait[last] ** 2
    taken = first = second = 0.0
    others = others_square = 0.0
    arriving = 0.0
    seen = list(enumerate(chances))
    chance = chances[-1]
    while (chance := chance * ratio) > 1e-9 and len(seen) < 20_000:
        seen.append((len(seen), chance))
    for n, p in seen:
        here = min(n, last)
        arriving += p * found.busy[here]
        others += p * found.others[here]
        others_square += p * found.others_square[here]
        for k in range(n, n + together):
            here, more = min(k, last), max(k - last, 0)
            wait = found.wait[here] + more / places
            taken += p * found.full[here]
            first += p * wait
            second += p * (wait * wait + varies + more / places**2 if more else found.square[here])
    taken, first, second = taken / together, first / together, second / together
    scv = max(second * taken / (first * first) - 1, 0.05) if first > 0 else 1.0
    each = max(arriving, 1e-12)
    return _Crowd(present, inside, min(taken, 1.0), scv, (others / each, others_square / each),
                  (first, second))  # fmt: skip


def _upto(n: int, power: int) -> float:
    """Return the sum of the first ``n`` whole numbers, or of their squares."""
    return n * (n + 1) / 2 if power == 1 else n * (n + 1) * (2 * n + 1) / 6


def crowd_behind(
    places: int,
    stations: Sequence[Server],
    waiting: float,
    which: int,
    arriving: float,
    loads: Sequence[float] = (),
) -> float:
    """Return how many requests a whole group has at one service behind it, on average.

    The group is taken as one pool with the places and CPUs of all its instances.

    Args:
        places: Requests the group takes at once.
        stations: The CPUs of the group and the services behind it.
        waiting: Time a request spends on plain waiting.
        which: The position of the service.
        arriving: Requests per second.
        loads: The share of each station that other groups need.
    """
    followed = min(places, _MOST_TOGETHER)
    busy = tuple((n, _rounded(t)) for n, t in stations)
    rates, there = _queue_inside(followed, busy, _rounded(waiting), which, _loads(loads, len(busy)))
    # Beyond the requests that are followed all go where the queue is.
    slope = there[-1] - there[-2] if followed > 1 else 0.0
    most = there[-1] + slope * (places - followed)
    use = arriving / rates[-1]
    if use >= 1:
        return most
    weight = total = 1.0
    found = 0.0
    for rate, queue in zip(rates, there, strict=True):
        weight *= arriving / rate
        total += weight
        found += weight * queue
    beyond = weight * use / (1 - use)
    farther = slope * min(1 / (1 - use), float(places - followed))
    return (found + beyond * (there[-1] + farther)) / (total + beyond)


def _loads(given: Sequence[float], count: int) -> tuple[float, ...]:
    """Round shares to 1%, one for each of ``count`` stations."""
    return tuple(round(min(x, 0.98), 2) for x in given) if any(given) else (0.0,) * count


def _rounded(value: float) -> float:
    """Round to about 1%, so nearly equal networks share one result."""
    if value <= 0:
        return 0.0
    return float(math.exp(round(math.log(value) * 100) / 100))


class Rest(NamedTuple):
    """Waiting until all requests of a batch are finished.

    Attributes:
        mean: Seconds after a request's own work, on average.
        scv: How much the whole wait of those that wait varies, before and after the own work.
    """

    mean: float
    scv: float


@dataclass(frozen=True, slots=True)
class Workers:
    """A server that takes only so many requests at once.

    A request holds a worker while it uses the CPU and while it waits for the answers of
    other services. With all workers taken, the next request waits outside. The rate at which
    ``k`` requests inside finish is found first (:func:`_throughputs`); the outside queue is
    then a birth and death process with those rates (flow-equivalent aggregation).

    Attributes:
        rates: Requests finished per second with 1, 2, ... requests inside.
        together: Requests that come at the same moment, as when one upload sets off ten jobs.
        batch: Most requests a worker takes at once, to work on them one after the other.
        hand: How requests are handed out to this and the servers like it.
        even: What the evenness of their arrivals makes of the queue.
    """

    rates: tuple[float, ...]
    together: int = 1
    batch: int = 1
    hand: Hand | None = None
    even: Regular | None = None

    @staticmethod
    def of(
        workers: int,
        stations: Sequence[Server],
        waiting_s: float,
        spread: float = 1.0,
        others: Sequence[float] = (),
        loads: Sequence[float] = (),
    ) -> Workers:
        """Build it from the time an average request needs at each station.

        Args:
            workers: Requests taken at once; more than 256 are treated as 256.
            stations: The CPU and the busy services behind it.
            waiting_s: Time spent waiting for everything else.
            spread: Squared coefficient of variation of the time at the first station, when it
                serves in order.
            others: Requests of others that are at each station meanwhile.
            loads: The share of each station that random requests from outside need.
        """
        busy = tuple((n, _rounded(t)) for n, t in stations if t > 0)
        waiting = _rounded(waiting_s)
        if not busy and waiting <= 0:
            waiting = 1e-6
        there: tuple[float, ...] = ()
        if any(others):
            there = tuple(_rounded(q) for q, (_, t) in zip(others, stations, strict=True) if t > 0)
        taken: tuple[float, ...] = ()
        if any(loads):
            kept = [x for x, (_, t) in zip(loads, stations, strict=True) if t > 0]
            taken = _loads(kept, len(kept))
        uneven = round(spread, 1) if stations and stations[0][1] > 0 else 1.0
        places = min(max(1, workers), _MOST_PLACES)
        return Workers(_throughputs(places, busy, waiting, max(uneven, 0.1), there, taken))

    @property
    def full_rate(self) -> float:
        """Requests per second with every worker taken."""
        return self.rates[-1]

    def at(self, use: float) -> tuple[float, float, float]:
        """Return the steady state at a share of :attr:`full_rate`.

        Returns:
            Requests in all (inside and out), requests inside, and the chance of finding
            every worker taken.
        """
        use = min(use, _NEARLY_FULL)
        if use <= 0:
            return 0.0, 0.0, 0.0
        if self.together > 1 or self.batch > 1:
            return self._crowd(use)[:3]
        arriving = use * self.full_rate
        weight = total = 1.0
        inside = 0.0
        for k, rate in enumerate(self.rates, start=1):
            weight *= arriving / rate
            total += weight
            inside += k * weight
        workers = len(self.rates)
        # Beyond the last worker the chances fall by the factor ``use`` each time.
        beyond = weight * use / (1 - use)
        outside = weight * use / (1 - use) ** 2
        total += beyond
        inside += workers * beyond
        outside, inside, taken = outside / total, inside / total, (weight + beyond) / total
        if self.hand is not None and self.hand.looks:
            against = self.against(use)
            outside *= against.waiting
            inside *= against.inside
            taken *= against.chance
        elif self.even is not None:
            outside, taken = outside * self.even.waiting, taken * self.even.chance
            # Those inside that wait for a CPU or a service are fewer too.
            working = min(use * self.full_rate / self.rates[0], inside)
            inside = working + (inside - working) * self.even.waiting
        return inside + outside, inside, taken

    def against(self, use: float) -> Compared:
        """Return how its queue compares with that of requests handed out at random."""
        return SAME if self.hand is None else compared(self.rates, self.hand, use)

    def wait_scv(self, use: float) -> float:
        """Return how much the wait of those that wait varies; 1 for an exponential time."""
        if (self.together <= 1 and self.batch <= 1) or use <= 0:
            return self.against(use).scv
        return self._crowd(use).scv

    def _crowd(self, use: float) -> _Crowd:
        # A single worker is as busy whether it takes one or ten.
        return _crowd(self.rates, self.together, self.batch, round(use * _GRID) or 1)

    def rest_of_batch(self, use: float, sure: float = 0.0, waiting: float = 0.0) -> Rest:
        """Return what waiting for the others of a batch adds to a wait.

        Args:
            use: A share of :attr:`full_rate`.
            sure: How much of the queue is there for certain.
            waiting: The requests that wait, which such a queue takes batches from.
        """
        if self.batch <= 1 or use <= 0:
            return Rest(0.0, 1.0)
        found = self._crowd(use)
        (wait, square), (others, others_square) = found.waits, found.others
        line = max(wait - others / 2, 0.0)
        square += line * others + others / 3 + others_square * 2 / 3
        whole = wait + others / 2
        scv = max(square * found.taken / (whole * whole) - 1, 0.05) if whole > 0 else 1.0
        most = max(min(float(self.batch), waiting) - 1, 0.0)
        each = len(self.rates) / self.full_rate
        return Rest(((1 - sure) * others + sure * most) / 2 * each, scv)

    def holding(self, present: float, wobble: float | None) -> tuple[float, float]:
        """Return who is inside a queue that is not settled.

        That is the number of requests, and the chance of finding every worker taken.

        Args:
            present: Requests in all, inside and out, on average.
            wobble: How much of that is chance (:class:`Moved`). As much as in a settled queue, and
                the requests inside are those of a settled queue as long as this one; not at
                all, and they are as many as there is room for.
        """
        low, high = 0.0, _NEARLY_FULL
        for _ in range(40):
            middle = (low + high) / 2
            if self.at(middle)[0] > present:
                high = middle
            else:
                low = middle
            if high - low < 1e-5 * (1 - low):
                break
        _, inside, taken = self.at((low + high) / 2)
        sure = 0.0 if wobble is None else 1 - wobble
        places = len(self.rates)
        there = (1 - sure) * inside + sure * min(present, places)
        return there, (1 - sure) * taken + sure * float(present >= places)
