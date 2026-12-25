"""Waiting time at a resource that several requests share.

A resource with ``servers`` identical servers (the CPUs of a machine, the workers of a
process) and random arrivals makes requests wait well before it is full. For exponential
service times that is the M/M/c queue, whose chance of waiting is Erlang's C formula
(:func:`erlang_c`). For other spreads the wait is scaled by ``(Ca² + Cs²) / 2``, where ``Ca``
and ``Cs`` are the coefficients of variation of the gaps between arrivals and of the service
time (Allen and Cunneen's approximation, exact for M/M/c and for M/G/1).

Two orders of service are modelled:

- ``in_order``: first come, first served (a worker pool, a connection pool, a queue). Everyone
  waits the same time on average, however short their own work is;
- ``shared``: the CPU is shared by every request in progress, as an operating system does it.
  A request is slowed in proportion to its own work, and the average does not depend on the
  spread of the service times. The variance follows the M/M/1 processor sharing result,
  ``(2 + p) / (2 - p)`` times that of first come, first served.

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
from operator import mul
from typing import Final, Literal

__all__ = [
    "Order",
    "Wait",
    "Workers",
    "erlang_b",
    "erlang_c",
    "in_system",
    "queue_wait",
    "settle",
    "sharing_variance",
]

type Order = Literal["in_order", "shared"]

_GRID: Final = 2000
"""Utilisation steps the cached formulas are rounded to."""
_NEARLY_FULL: Final = 1.0 - 1e-9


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


def sharing_variance(chance: float) -> float:
    """Return how much more the time varies when work is shared than when it is in order.

    Args:
        chance: The chance of finding every server busy, which is the utilisation for one
            server.
    """
    found = min(max(chance, 0.0), 1.0)
    return (2 + found) / (2 - found)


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


@lru_cache(maxsize=4096)
def _throughputs(workers: int, stations: tuple[Server, ...], waiting: float) -> tuple[float, ...]:
    """Return the requests finished per second with 1 to ``workers`` requests inside.

    Inside, a request alternates between stations (the CPU, a database) and plain waiting.
    That is a closed queueing network with a product form: the weight of ``j`` requests at a
    station is ``prod(time / min(i, servers))`` and of ``j`` waiting is ``waiting ** j / j!``.
    Buzen's convolution of these weights gives the rate for every number inside.
    """
    # Scale all times by the total so the weights stay near one.
    scale = waiting + sum(t for _, t in stations)
    if scale <= 0:
        return tuple(1e12 for _ in range(workers))
    weights = [1.0]
    for j in range(1, workers + 1):
        weights.append(weights[-1] * waiting / scale / j)
    for servers, time in stations:
        own = [1.0]
        for j in range(1, workers + 1):
            own.append(own[-1] * time / scale / min(j, servers))
        if servers == 1:  # the common case needs no double loop
            ratio, running, mixed = time / scale, 0.0, []
            for value in weights:
                running = running * ratio + value
                mixed.append(running)
            weights = mixed
        else:
            weights = [
                sum(map(mul, weights[: k + 1], reversed(own[: k + 1]))) for k in range(workers + 1)
            ]
    return tuple(
        weights[k - 1] / weights[k] / scale if weights[k] > 0 else 0.0
        for k in range(1, workers + 1)
    )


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
    def of(workers: int, stations: Sequence[Server], waiting_s: float) -> Workers:
        """Build it from the time an average request needs at each station.

        Args:
            workers: Requests taken at once; more than 256 are treated as 256.
            stations: The CPU and the busy services behind it.
            waiting_s: Time spent waiting for everything else.
        """
        busy = tuple((n, _rounded(t)) for n, t in stations if t > 0)
        waiting = _rounded(waiting_s)
        if not busy and waiting <= 0:
            waiting = 1e-6
        return Workers(_throughputs(min(max(1, workers), 256), busy, waiting))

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
