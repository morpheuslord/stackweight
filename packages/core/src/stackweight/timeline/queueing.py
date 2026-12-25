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
from typing import Final, Literal

from stackweight.timeline.uneven import finished

__all__ = [
    "Order",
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


def settle(
    level: Callable[[float], float], present: float, arriving: float, full_rate: float, step: float
) -> tuple[float, float]:
    """Move the number of requests in the system over one time step.

    Solves ``L' = L + step * (arriving - full_rate * x)`` with ``L' = level(x)``: an implicit
    step, stable for any length, that lands on the steady state when the queue settles
    faster than the step.

    Args:
        level: The steady number in the system at a utilisation (:func:`in_system`).
        present: Requests in the system when the step starts.
        arriving: Requests arriving per second.
        full_rate: Requests per second finished when all servers are busy.
        step: Length of the step in seconds.

    Returns:
        The requests in the system at the end, and the share of the servers in use over the
        step.
    """
    if full_rate <= 0:
        return present + step * arriving, 1.0
    total = present + step * arriving
    if total <= 0:
        return 0.0, 0.0
    capacity = step * full_rate
    if total > capacity and level(_NEARLY_FULL) + capacity <= total:
        return total - capacity, 1.0
    low, high = 0.0, min(1.0, total / capacity)
    for _ in range(40):
        middle = (low + high) / 2
        if level(middle) + capacity * middle > total:
            high = middle
        else:
            low = middle
        if high - low < 1e-6:
            break
    use = (low + high) / 2
    if use < 0.999:  # over a long step the difference below would be all rounding
        return level(use), use
    return max(0.0, total - capacity * use), use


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
    # Scale all times by the total so the weights stay near one.
    scale = waiting + sum(t for _, t in stations)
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
    scale = waiting + sum(t for _, t in stations)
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


@dataclass(frozen=True, slots=True)
class Workers:
    """A server that takes only so many requests at once.

    A request holds a worker while it uses the CPU and while it waits for the answers of
    other services. With all workers taken, the next request waits outside. The rate at which
    ``k`` requests inside finish is found first (:func:`_throughputs`); the outside queue is
    then a birth and death process with those rates (flow-equivalent aggregation).

    Attributes:
        rates: Requests finished per second with 1, 2, ... requests inside.
    """

    rates: tuple[float, ...]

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
        return (inside + outside) / total, inside / total, (weight + beyond) / total
