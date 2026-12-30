"""How long a request really waits when the capacity changes while it does.

At each step a simulation knows how many requests wait and how fast they are worked off at that
moment. Dividing the two is the wait of a new request only if nothing changes until its turn. But a
backlog is what makes a group grow: by the time the request is served there are more workers, and
it waited less. On a CPU that all requests share it is the other way round while a backlog grows: a
request is slowed by those that come after it too, and the more work it has, the more of them it
meets. That holds for the part of a request that is on such a CPU: a cache that fills makes answers
quicker, not the database. Once the whole run is known, :func:`look_ahead` follows each arrival to
its end.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Sequence
from functools import lru_cache
from itertools import accumulate
from typing import TYPE_CHECKING, Final, NamedTuple

from stackweight.timeline.facts import value_of

if TYPE_CHECKING:
    from stackweight.timeline.model import LoadModel
    from stackweight.timeline.simulate import Series

__all__ = ["Beside", "look_ahead"]


_AMONG: Final[dict[float | None, float]] = {0.5: 0.4, 0.05: 0.78, 0.01: 0.8}
"""How far a step's crowd has come from its shortest to its longest for the request whose time a
percentile is, by the share of the requests that take longer. The slowest are mostly those that meet
most others. Against simulated spikes; with a crowd that goes from nothing to its longest and stays,
it would be 0.39, 0.6 and 0.66, and one that grows on makes the later ones longer still."""


class Beside(NamedTuple):
    """The part of an action that is on a CPU all requests share, at one step.

    Attributes:
        share: The share of the answered requests that had it.
        mean: How long it took them, in milliseconds.
        older: The share of the requests that come to the instances with the longest queue; all of
            them when the queues are alike.
        newest: How long it takes at the others.
        longest: How long it takes there.
        left: How many of these are older instances with a backlog that others have joined; 0 when
            there are none.
        wobble: How much of the queue there is chance.
    """

    share: float
    mean: float
    older: float
    newest: float
    longest: float
    left: float = 0.0
    wobble: float = 0.0


def look_ahead(model: LoadModel, series: Series, step: float) -> None:
    """Correct the response times of a run for the capacity that came later.

    Args:
        model: The model.
        series: The figures of the run; response times and ages are changed in place.
        step: Seconds of a step.
    """
    timeout = model.clients.timeout
    patience = (timeout if timeout is not None else value_of("client.timeout_s")) * 1000
    for p, waiting in series.waiting.items():
        here = [i for i, a in enumerate(model.actions) if a.handler == p]
        if not here or not waiting or max(series.age[p]) <= step:
            continue
        served = [sum(series.served[i][n] for i in here) * step for n in range(len(waiting))]
        waits, ages = _in_turn(waiting, served, step)
        for i in here:
            for n, (wait, age) in enumerate(zip(waits, series.age[p], strict=True)):
                if age <= step:
                    continue
                change = (wait - age) * 1000
                for figures in (series.mean, series.p50, series.p95, series.p99):
                    figures[i][n] = max(figures[i][n] + change, 0.0)
        series.age[p][:] = [
            min(now, before) if before > step else before
            for now, before in zip(ages, series.age[p], strict=True)
        ]
    for i, legs in series.beside.items():
        usual = list(series.mean[i])
        for leg in legs:
            if max((one.mean for one in leg), default=0) <= step * 500:
                continue
            changed = [_on_shared(leg, usual, figures[i], tail, step)
                       for figures, tail in ((series.mean, None), (series.p50, 0.5),
                                             (series.p95, 0.05), (series.p99, 0.01))]  # fmt: skip
            for figures, times in zip(
                (series.mean, series.p50, series.p95, series.p99), changed, strict=True
            ):
                figures[i][:] = [
                    min(time, max(patience, now))
                    for time, now in zip(times, figures[i], strict=True)
                ]


def _on_shared(
    leg: Sequence[Beside], usual: Sequence[float], times: Sequence[float], tail: float | None,
    step: float,
) -> list[float]:  # fmt: skip
    """Return one of the figures of an action for the crowd that a shared CPU has later.

    A request stays at its instance. When others join, the crowd there gets no smaller for that, so
    who came before them, and who comes to an old instance after, follows the longest queue.

    Args:
        leg: The part of the action that is on the CPU, at each step.
        usual: The average time of the action.
        times: The figure.
        tail: The share of the requests that take longer than it; None for the average.
        step: Seconds of a step.
    """
    new, old = [one.newest for one in leg], [one.longest for one in leg]
    # Longer work meets more of those that come later, and more of what is added.
    own = [
        time * one.mean / whole if whole > 0 else 0.0
        for time, one, whole in zip(times, leg, usual, strict=True)
    ]
    among = _AMONG.get(tail, 0.5)
    sizes = [a / max(b, 1e-6) for a, b in zip(own, old, strict=True)]
    at_new = at_old = _sharing(old, step, sizes, among=among)
    if new != old:
        sizes = [a / max(b, 1e-6) for a, b in zip(own, new, strict=True)]
        at_new = _sharing(new, step, sizes, steady=False, among=among)
    out = []
    for time, part, one, first, second in zip(times, own, leg, at_new, at_old, strict=True):
        if tail is None:
            of_old = one.older * one.longest / one.mean if one.mean > 0 else 0.0
            factor = of_old * second + (1 - of_old) * first
        else:  # so many wait longer, so they are those at the old instances when these are enough
            factor = second if one.older > tail else first
        out.append(max(time + one.share * part * (factor - 1), 0.0))
    return out


def _in_turn(
    waiting: Sequence[float], served: Sequence[float], step: float
) -> tuple[list[float], list[float]]:
    """Return how long an arrival at each step waits, and how long the oldest one has waited.

    Requests are served in order, so the one that comes when ``n`` have come leaves when ``n``
    have left.
    """
    left = list(accumulate(served))
    come = [there + gone for there, gone in zip(waiting, left, strict=True)]
    half = [(before + after) / 2 for before, after in zip([0.0, *come], come, strict=False)]
    half[0] = max(come[0] - served[0] / 2, 0.0)
    rate = max(served[-1], 1e-12) / step
    waits: list[float] = []
    ages: list[float] = []
    for n, number in enumerate(half):  # those that come in the middle of the step
        k = bisect_left(left, number, lo=n)
        if k >= len(left):  # it is still there when the run ends
            ends = (len(left) - 1) * step + (number - left[-1]) / rate
        else:
            before = left[k - 1] if k else 0.0
            ends = (k - 1) * step + step * (number - before) / max(left[k] - before, 1e-12)
        waits.append(max(ends - (n - 0.5) * step, 0.0))
        first = bisect_left(come, left[n], hi=n + 1)
        ages.append(max(n - first, 0) * step)
    return waits, ages


def _sharing(
    crowds: Sequence[float],
    step: float,
    sizes: Sequence[float] | None = None,
    *,
    steady: bool = True,
    among: float = 0.5,
) -> list[float]:
    """Return what share of the time a crowd suggests a request on a shared CPU takes.

    With a crowd that would take ``m`` seconds a request, ``1 / m`` of a request is done each
    second. It ends when these parts add up to its size. In between two steps the crowd lies on the
    line that joins them, so its parts add up to a logarithm.

    Args:
        crowds: The time a crowd suggests at the end of each step, in milliseconds.
        step: Seconds of a step.
        sizes: How many times the usual work the request of each step is; one when None.
        steady: Whether the crowd is the same one all the time. When not, one that is shorter than
            before is another one, and was as short from the start of the step.
        among: Which of the requests of a step is followed, from the one that comes at its
            shortest crowd, 0, to the one at its longest, 1.
    """
    begins, ends, done = _path(tuple(crowds), step, steady=steady)
    out: list[float] = []
    for n, (before, after) in enumerate(zip(begins, ends, strict=True)):
        size = sizes[n] if sizes is not None else 1.0
        if max(before, after) * size <= step / 10:  # the crowd hardly changes while it is there
            out.append(1.0)
            continue
        gone = among if after > before else 1 - among  # what is over of the step when it comes
        there = before + (after - before) * gone
        rises, rest = (after - before) / step, _done(there, after, step * (1 - gone))
        if size <= rest:
            out.append(_takes(there, rises, size) / (after * size))
            continue
        until = done[n + 1] + size - rest
        k = bisect_left(done, until, lo=n + 1) - 1
        if k >= len(ends):  # it ends after the run: the crowd is taken to stay as it is then
            took = (len(ends) - n - gone) * step + (until - done[-1]) * ends[-1]
        else:
            took = (k - n - gone) * step
            took += _takes(begins[k], (ends[k] - begins[k]) / step, until - done[k])
        out.append(took / (after * size))
    return out


@lru_cache(maxsize=4)
def _path(
    crowds: tuple[float, ...], step: float, *, steady: bool
) -> tuple[list[float], list[float], list[float]]:
    """Return a crowd in seconds at the start and at the end of each step, and what is done by then.

    The figures of an action follow the same crowd one after the other.
    """
    ends = [max(m, 1e-6) / 1000 for m in crowds]
    begins = [ends[0], *ends[:-1]] if ends else []
    if not steady:
        begins = list(map(min, begins, ends))
    each = (_done(a, b, step) for a, b in zip(begins, ends, strict=True))
    return begins, ends, [0.0, *accumulate(each)]


def _done(before: float, after: float, seconds: float) -> float:
    """Return how many usual requests are done in a time in which a crowd changes evenly."""
    if abs(after - before) <= 1e-6 * before:
        return seconds / before
    return seconds * math.log(after / before) / (after - before)


def _takes(begins: float, rises: float, size: float) -> float:
    """Return how long a request takes when its crowd rises by so much a second."""
    if abs(rises) * size <= 1e-6:
        return begins * size
    return begins * math.expm1(rises * size) / rises
