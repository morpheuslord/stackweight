"""How sure a response time near the limit can be.

Close to full, a queue lives from chance. Two runs of the same system at 95% for ten minutes can
show averages that differ by half, and one percent more or less capacity moves them as much. One
number then says more than anybody can know, so the result gives a range as well.

The range has two parts:

- chance: the average over a time of ``n`` requests at a use of ``p`` has a relative standard
  deviation of about ``2 / ((1 - p) * sqrt(n))`` for random arrivals and work (Whitt, 1989,
  "Planning queueing simulations"), more for uneven work;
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
from typing import TYPE_CHECKING, Final

from stackweight.timeline.awaiting import reached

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
    """

    use: float
    per_s: float
    spread: float = 1.0
    wobble: float = 1.0

    def deviation(self, window_s: float = WINDOW_S) -> float:
        """Return the relative standard deviation of the time spent queueing."""
        # A window shorter than a busy period shows a part of it, not many times the average.
        if self.use >= 1:
            return math.hypot(self.wobble, _OVERLOAD)
        requests = max(self.per_s * self.use * window_s, 1.0)
        chance = 2 * math.sqrt(self.spread / requests) / (1 - self.use)
        return math.hypot(min(chance, self.wobble), _MODEL)


def busiest(found: Iterable[Crowded]) -> Crowded | None:
    """Return the fullest one when it is close enough to its limit to matter."""
    top = max(found, key=lambda c: c.use, default=None)
    return top if top is not None and top.use >= CERTAIN_BELOW else None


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
        out.append(Crowded(use[s], visits / use[s] / max(count, 1e-9), (1 + station.spread) / 2,
                           wobble[s] if wobble is not None else 1.0))  # fmt: skip
    for handler in {a.handler for a in way if a.handler >= 0}:
        if model.pools[handler].workers is None:
            continue
        taken = worker_use[handler]
        if taken >= CERTAIN_BELOW:
            here = sum(r for r, a in zip(rates, model.actions, strict=True) if a.handler == handler)
            chance = door_wobble[handler] if door_wobble is not None else 1.0
            out.append(Crowded(taken, here / taken / max(ready[handler], 1e-9), wobble=chance))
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
) -> tuple[float, float]:
    """Return the low and the high end of a response time.

    Args:
        value: The time the model gives.
        idle: What of it is there with nothing else running, which is certain.
        crowded: What it waits for.
        window_s: The length of the measurement it is for.
        counted: The relative standard deviation :func:`counted_from` gives.
    """
    fixed = min(idle, value)
    queued = value - fixed
    factor = math.exp(_EIGHT_OF_TEN * crowded.deviation(window_s))
    few = _EIGHT_OF_TEN * counted * value
    down = math.hypot(queued - queued / factor, few)
    return max(value - down, 0.0), value + math.hypot(queued * factor - queued, few)
