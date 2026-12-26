"""How sure a response time near the limit can be.

Close to full, a queue lives from chance. Two runs of the same system at 95% for ten minutes can
show averages that differ by half, and one percent more or less capacity moves them as much. One
number then says more than anybody can know, so the result gives a range as well.

The range has two parts:

- chance: the average over a time of ``n`` requests at a use of ``p`` has a relative standard
  deviation of about ``2 / ((1 - p) * sqrt(n))`` for random arrivals and work (Whitt, 1989,
  "Planning queueing simulations"), more for uneven work. That is so when the time is long enough
  for many queues to come and go. Requests that share one queue are not independent, and in a short
  time there is only that queue: then the measurement varies as much as the queue itself, which is
  nearly always shorter than its average and now and then much longer;
- the model: how far it was off against simulated systems this busy
  (``tools/realism/simulated.py``).

Eight of ten measurements of ten minutes should fall inside it, on a machine that does nothing
else. It does not cover what the definition gets wrong: work that takes 5% longer than it says
matters more than all of this.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Final

from stackweight.timeline.awaiting import reached
from stackweight.timeline.distribution import gamma_quantile

if TYPE_CHECKING:
    from stackweight.timeline.model import LoadModel

__all__ = [
    "CERTAIN_BELOW",
    "WINDOW_S",
    "Crowded",
    "busiest",
    "counted_from",
    "limits_of",
    "on_way",
]

CERTAIN_BELOW: Final = 0.85
"""Under this use a response time is given without a range."""
WINDOW_S: Final = 600.0
"""The range is that of measurements this long."""
_MODEL: Final = 0.08
"""Standard deviation of the model's own error in the time spent queueing."""
_OVERLOAD: Final = 0.2
"""The same for a queue that grows: against simulated spikes."""
_EIGHT_OF_TEN: Final = 1.28


@dataclass(frozen=True, slots=True)
class Crowded:
    """The fullest thing on a request's way.

    Attributes:
        use: The share of it in use.
        per_s: Requests a second it finishes when it is full.
        spread: How uneven arrivals and work are, ``(Ca² + Cs²) / 2``.
        wobble: How much of its queue is chance, the standard deviation over the average: 1 for a
            queue that has settled, less for one that grows because there is too much work.
        count: How many of them share the requests, each with a queue of its own.
        varies: Squared variation of the time in one and the same queue: that of the work of a
            request on a shared CPU, nothing in a line.
    """

    use: float
    per_s: float
    spread: float = 1.0
    wobble: float = 1.0
    count: float = 1.0
    varies: float = 0.0

    def deviation(self, window_s: float = WINDOW_S) -> float:
        """Return the relative standard deviation of the time spent queueing."""
        return math.hypot(self._chance(window_s), _OVERLOAD if self.use >= 1 else _MODEL)

    def _chance(self, window_s: float) -> float:
        """Return what of it is chance: the average of the queue over a while differs."""
        apart = self.wobble / math.sqrt(max(self.count, 1.0))
        if self.use >= 1 or self.wobble <= 0:
            return apart
        requests = max(self.per_s * self.use * window_s, 1.0)
        settled = 2 * math.sqrt(self.spread / requests) / (1 - self.use)
        # How often the queue is replaced by another one meanwhile, from the two extremes: over a
        # long time it varies as Whitt says, at one moment as much as the queue.
        fades = 2 * (self.wobble / settled) ** 2
        if fades < 1e-3:
            return apart
        return apart * math.sqrt(2 * (fades - 1 + math.exp(-fades))) / fades

    def ends(
        self, window_s: float = WINDOW_S, counted: float = 0.0, *, tail: bool = False
    ) -> tuple[float, float]:
        """Return what eight of ten measurements are between, over the time spent queueing.

        Args:
            window_s: The length of a measurement.
            counted: The relative standard deviation :func:`counted_from` gives.
            tail: Whether it is that of the 95th percentile. That of all moments has the longest
                queues in it, which most measurements never meet.
        """
        # The queue and the few requests that are counted in it differ independently.
        deviation = math.hypot(self.deviation(window_s), counted)
        shorter = 1.0
        if tail:
            shorter -= min(self._chance(window_s), 1.0) ** 2 * (1 - _in_one_queue(self.varies))
        low, high = (gamma_quantile(1.0, deviation**2, level) for level in (0.1, 0.9))
        return shorter * low, shorter * high


@lru_cache(maxsize=256)
def _in_one_queue(varies: float) -> float:
    """Return the 95th percentile of the time in a queue of average length, over that in any queue.

    The queue has an exponential length, and a request's time is its work times that length.
    """
    varies = round(min(varies, 4.0), 1)
    if varies <= 0:
        return -1 / math.log(0.05)
    work = [gamma_quantile(1.0, varies, (n + 0.5) / 200) for n in range(200)]
    low, high = 0.0, 100.0
    for _ in range(40):
        middle = (low + high) / 2
        longer = sum(math.exp(-middle / max(size, 1e-9)) for size in work) / len(work)
        low, high = (middle, high) if longer > 0.05 else (low, middle)
    return min(gamma_quantile(1.0, varies, 0.95) / low, 1.0)


def busiest(found: Iterable[Crowded]) -> Crowded | None:
    """Return the fullest one when it is close enough to its limit to matter."""
    top = max(found, key=lambda c: c.use, default=None)
    return top if top is not None and top.use >= CERTAIN_BELOW else None


def _apart(model: LoadModel, pool: int, count: float) -> float:
    """Return how many queues of their own the instances of a pool have.

    With a balancer that gives a request to the least busy one, their queues are one line.
    """
    given = model.pools[pool].group.dispatch
    looks = given is not None and given.algorithm in ("least_requests", "two_choices")
    return 1.0 if looks else count


def on_way(
    model: LoadModel,
    action: int,
    rates: Sequence[float],
    use: Sequence[float],
    worker_use: Sequence[float],
    ready: Sequence[float],
    wobble: Sequence[float] | None = None,
    door_wobble: Sequence[float] | None = None,
) -> list[Crowded]:
    """Return what the requests of an action wait for: queues and places for requests.

    Args:
        model: The model.
        action: The action's position.
        rates: Events per second by action.
        use: Use of each station.
        worker_use: Use of the places for requests, by pool.
        ready: Instances by pool.
        wobble: How much of the queue at each station is chance; all of it when None.
        door_wobble: The same of the queue for a place, by pool.
    """
    out: list[Crowded] = []
    way = [model.actions[a] for a in (action, *reached(model, action))]
    for s in {leg.station for a in way for leg in a.legs if leg.station >= 0}:
        station = model.stations[s]
        if station.kind != "queue" or use[s] < CERTAIN_BELOW:
            continue
        visits = sum(rates[a] * n for a, n in station.visits.items()) or rates[action]
        count = ready[station.pool] if station.per_instance else 1.0
        if station.per_instance:
            count = _apart(model, station.pool, count)
        uneven = station.mixed(rates)[2]
        out.append(Crowded(use[s], visits / use[s] / max(count, 1e-9), (1 + uneven) / 2,
                           wobble[s] if wobble is not None else 1.0, count,
                           station.spread if station.order != "in_order" else 0.0))  # fmt: skip
    for handler in {a.handler for a in way if a.handler >= 0}:
        if model.pools[handler].workers is None:
            continue
        taken = worker_use[handler]
        if taken >= CERTAIN_BELOW:
            here = sum(r for r, a in zip(rates, model.actions, strict=True) if a.handler == handler)
            chance = door_wobble[handler] if door_wobble is not None else 1.0
            count = _apart(model, handler, ready[handler])
            out.append(
                Crowded(
                    taken,
                    here / taken / max(count, 1e-9),
                    wobble=chance,
                    count=count,
                )
            )
    return out


def counted_from(per_s: float, level: float | None = None, window_s: float = WINDOW_S) -> float:
    """Return the relative standard deviation of a figure because it is counted from few requests.

    For times that fall off like an exponential one: the average of ``n`` of them, or the time
    that the share ``level`` stays under.
    """
    requests = max(per_s * window_s, 1.0)
    if level is None:
        return 1 / math.sqrt(requests)
    return math.sqrt(level / (1 - level) / requests) / -math.log(1 - level)


def limits_of(
    value: float,
    idle: float,
    crowded: Crowded,
    window_s: float = WINDOW_S,
    counted: float = 0.0,
    *,
    tail: bool = False,
) -> tuple[float, float]:
    """Return the low and the high end of a response time.

    Args:
        value: The time the model gives.
        idle: What of it is there with nothing else running, which is certain.
        crowded: What it waits for.
        window_s: The length of the measurement it is for.
        counted: The relative standard deviation :func:`counted_from` gives.
        tail: Whether it is a 95th percentile and not an average.
    """
    fixed = min(idle, value)
    queued = value - fixed
    least, most = crowded.ends(window_s, counted, tail=tail)
    few = _EIGHT_OF_TEN * counted * fixed
    low = value - math.hypot(max(queued - queued * least, 0.0), few)
    high = value + math.hypot(max(queued * most - queued, 0.0), few)
    return max(low, 0.0), high
