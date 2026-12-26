"""How long a request really waits when the capacity changes while it does.

At each step a simulation knows how many requests wait and how fast they are worked off at that
moment. Dividing the two is the wait of a new request only if nothing changes until its turn. But a
backlog is what makes a group grow: by the time the request is served there are more workers, and
it waited less. On a CPU that all requests share it is the other way round while a backlog grows: a
request is slowed by those that come after it too. That holds for the part of a request that is
on such a CPU: a cache that fills makes answers quicker, not the database. Once the whole run is
known, :func:`look_ahead` follows each arrival to its end.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
from itertools import accumulate
from typing import TYPE_CHECKING

from stackweight.timeline.facts import value_of

if TYPE_CHECKING:
    from stackweight.timeline.model import LoadModel
    from stackweight.timeline.simulate import Series

__all__ = ["look_ahead"]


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
        mean = series.mean[i]
        for leg in legs:
            times = [time for _, time in leg]
            if max(times, default=0) <= step * 500:
                continue
            for n, factor in enumerate(_sharing(times, step)):
                if factor == 1 or mean[n] <= 0:
                    continue
                share, time = leg[n]
                change = max(1 + share * time * (factor - 1) / mean[n], 0.0)
                for figures in (series.mean, series.p50, series.p95, series.p99):
                    figures[i][n] = min(figures[i][n] * change, max(patience, figures[i][n]))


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


def _sharing(mean: Sequence[float], step: float) -> list[float]:
    """Return what share of the time a crowd suggests a request on a shared CPU takes.

    With a crowd that would take ``m`` seconds a request, ``1 / m`` of a request is done each
    second. It ends when these parts add up to one.
    """
    done = list(accumulate(step * 1000 / max(m, 1e-6) for m in mean))
    out: list[float] = []
    for n, m in enumerate(mean):
        own = done[n] - (done[n - 1] if n else 0.0)
        begun = done[n] - own / 2  # it comes in the middle of the step
        k = bisect_left(done, begun + 1, lo=n)
        if k == n or k >= len(done):  # it ends in the same step, or after the run
            out.append(1.0)
            continue
        took = (k - n - 0.5) * step + step * (begun + 1 - done[k - 1]) / (done[k] - done[k - 1])
        out.append(took * 1000 / m)
    return out
