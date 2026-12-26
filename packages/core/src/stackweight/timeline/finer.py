"""Playing a long step in parts, and making one step of them again.

A step may be a minute, or half an hour of a week. A group adds instances within seconds of a
reading, and what waits meanwhile decides how long answers take. So where a group scales, no part
is longer than two minutes, and while its load or its count moves none is much longer than the
time between two looks at a metric. The figures of a step are then those of its parts: averages
for rates and times, the most for what is paid at once.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Final

from stackweight.timeline.profiles import Curve

if TYPE_CHECKING:
    from stackweight.timeline.simulate import Series

__all__ = ["CALM_S", "MOVING_S", "Rows", "join_parts", "rows_of"]

CALM_S: Final = 120.0
"""The longest part while nothing changes: that of a week without a step of its own."""
MOVING_S: Final = 20.0
"""The longest one while the load or the count of a group moves."""

type Rows = tuple[tuple[float, ...], ...]
"""The multipliers of one step: for each of its parts, one figure per action."""


def rows_of(curves: Sequence[Curve], n: int) -> Rows:
    """Return the multipliers of step ``n``, in as many parts as the curves know."""
    most = max((len(c.inside[n]) for c in curves if c.inside), default=1)
    columns = [
        c.inside[n] if c.inside and len(c.inside[n]) == most else (c.values[n],) * most
        for c in curves
    ]
    return tuple(zip(*columns, strict=True)) or ((),) * most


def join_parts(series: Series, lengths: Sequence[float]) -> None:
    """Make one step of the last figures, those of its parts.

    Args:
        series: The figures; each list ends with one per part.
        lengths: The length of each part.
    """
    count, total = len(lengths), math.fsum(lengths)
    even = [n / total for n in lengths]

    def average(column: list[float], weights: Sequence[float] = even) -> None:
        found = column[-count:]
        del column[-count:]
        same = all(x == found[0] for x in found)
        column.append(found[0] if same else math.sumprod(weights, found))

    def pick[T](column: list[T], choose: Callable[[list[T]], T]) -> None:
        found = column[-count:]
        del column[-count:]
        column.append(choose(found))

    def longest(found: list[float]) -> float:
        held: dict[float, float] = {}
        for value, length in zip(found, lengths, strict=True):
            held[value] = held.get(value, 0.0) + length
        return max(held, key=lambda v: held[v])

    for offered, attempts, served, errors, *times in series.by_action:
        came = [n * x for n, x in zip(even, offered[-count:], strict=True)]
        all_came = math.fsum(came)
        by_request = [x / all_came for x in came] if all_came > 0 else even
        for column in (errors, *times):
            average(column, by_request)
        for column in (offered, attempts, served):
            average(column)
    for split in series.split.values():
        average(split.kept)
        average(split.variance)
    for rows in (series.use, series.lost, series.wobble, series.door_wobble, series.billed):
        for column in rows:
            average(column)
    for table in (
        series.waiting, series.age, series.worker_use, series.occupied, series.cold,
        series.uneven, series.blind, series.hosts_billed,
    ):  # fmt: skip
        for column in table.values():
            average(column)
    for column in series.ready:
        pick(column, longest)
    for column in (*series.paid, *series.hosts.values()):
        pick(column, max)
    for column in series.surplus.values():
        pick(column, math.fsum)
    for column in (*series.credits.values(), *series.capacity.values()):
        pick(column, lambda found: found[-1])
    for watched in series.watched.values():
        pick(watched, lambda found: max(found, key=lambda w: (w.asks - w.high, w.seen)))
    for legs in series.beside.values():
        for leg in legs:
            pick(leg, lambda found: _together(found, even))


def _together(
    found: Sequence[tuple[float, float]], weights: Sequence[float]
) -> tuple[float, float]:
    """Join shares of requests and the times these took."""
    share = math.fsum(w * s for w, (s, _) in zip(weights, found, strict=True))
    if share <= 0:
        return 0.0, 0.0
    return share, math.fsum(w * s * t for w, (s, t) in zip(weights, found, strict=True)) / share
