"""Playing a long step in parts, and making one step of them again.

A step may be a minute, or half an hour of a week. A group adds instances within seconds of a
reading, and what waits meanwhile decides how long answers take. So where a group scales, no part
is longer than two minutes, and while its load or its count moves none is much longer than the
time between two looks at a metric. The figures of a step are then those of its parts: averages
for rates and times, the most for what is paid at once.

The other way round, a few steps are played as one while nothing is near a limit and the load
hardly changes. What lies between two of them is then on the line that joins them.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Iterator, Sequence
from itertools import accumulate
from typing import TYPE_CHECKING, Any, Final

from stackweight.timeline.ahead import Beside
from stackweight.timeline.profiles import Curve

if TYPE_CHECKING:
    from stackweight.timeline.simulate import Series
    from stackweight.timeline.stands import Stand

__all__ = [
    "CALM_S",
    "MOVING_S",
    "QUICK_S",
    "STILL_S",
    "Rows",
    "alike",
    "join_parts",
    "rows_of",
    "spread_out",
]

CALM_S: Final = 120.0
"""The longest part while nothing changes: that of a week without a step of its own."""
MOVING_S: Final = 20.0
"""The longest one while the load or the count of a group moves."""
QUICK_S: Final = 10.0
"""The longest one just after a change of a group that follows the length of a queue."""
STILL_S: Final = 300.0
"""The longest that steps make together where no group scales either."""
_ALIKE: Final = 0.02
"""How far the load of such steps may be apart."""
_BENDS: Final = 0.15
"""And how far as a share of what is left of the fullest limit. Waits grow as ``1 / (1 - use)``, so
the average over such steps is within 0.2% of what the average load gives."""
_FAR: Final = 0.05
"""Steps whose load is further apart than this are not joined by a line."""
_FAILS: Final = 0.001
"""Nor are those whose shares of failed requests are: past the end of a line none would be left."""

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


def alike(rows: Sequence[Rows], n: int, most: int, use: float) -> int:
    """Return how many steps from ``n`` on have about the same load, ``most`` at the most.

    The fuller the fullest limit is, the more a little more load does.
    """
    apart = min(_ALIKE, _BENDS * (1 - use))
    first, count = rows[n][0], 1
    while count < most and n + count < len(rows):
        for part in rows[n + count]:
            for a, b in zip(part, first, strict=True):
                if abs(a - b) > apart * b:
                    return count
        count += 1
    return count


def _smooth(series: Series) -> Iterator[list[float]]:
    """Yield the figures that change little by little with the load."""
    for columns in series.by_action:
        yield from columns
    for split in series.split.values():
        yield split.kept
        yield split.variance
    for rows in (series.use, series.lost, series.wobble, series.door_wobble):
        yield from rows
    for table in (
        series.waiting, series.age, series.worker_use, series.occupied, series.cold,
        series.uneven, series.blind, series.beyond_kept, series.refused,
        series.serving, series.idle,
    ):  # fmt: skip
        yield from table.values()


def spread_out(series: Series, counts: Sequence[int], breaks: Collection[int] = ()) -> None:
    """Give every step its figures where some were played together.

    Args:
        series: The figures, one of each for every play.
        counts: How many steps each of them was.
        breaks: Steps in which something goes wrong, which the ones before know nothing of.
    """
    ends = list(accumulate(counts))
    middles = [end - (count + 1) / 2 for end, count in zip(ends, counts, strict=True)]
    linked = [
        ends[k] not in breaks
        and all(abs(c[k] - c[k + 1]) <= _FAR * max(c[k], c[k + 1]) for c in series.offered)
        and all(c[k] == c[k + 1] for c in series.ready)
        and all(abs(e[k] - e[k + 1]) <= _FAILS for _, _, _, e, *_ in series.by_action)
        for k in range(len(counts) - 1)
    ]
    # Which two plays a step lies between, and how far it is from the first to the second.
    between: list[tuple[int, int, float]] = []
    for k, count in enumerate(counts):
        for n in range(ends[k] - count, ends[k]):
            near = (k - 1, k + 1) if n < middles[k] else (k + 1, k - 1)
            other = next(
                (m for m in near if 0 <= m < len(counts) and linked[min(k, m)]), k
            )  # the line goes on past the first and the last
            if n == middles[k] or other == k:
                between.append((k, k, 0.0))
            else:
                between.append((k, other, (n - middles[k]) / (middles[other] - middles[k])))
    for column in _smooth(series):
        column[:] = [
            column[a] if share == 0 else max(column[a] + share * (column[b] - column[a]), 0.0)
            for a, b, share in between
        ]
    for came, tries, _, _, _, half, most, nearly_all in series.by_action:
        tries[:] = map(max, came, tries)
        # Where a queue begins one of them bends and the others don't yet.
        most[:] = map(max, half, most)
        nearly_all[:] = map(max, most, nearly_all)
    for used in series.surplus.values():
        used[:] = [x / count for x, count in zip(used, counts, strict=True)]
    held: list[list[Any]] = [
        *series.ready, *series.paid, *series.billed, *series.hosts.values(),
        *series.hosts_billed.values(), *series.credits.values(), *series.surplus.values(),
        *series.capacity.values(), *series.watched.values(), *series.kept.values(),
        *series.stands.values(), *series.units.values(), *series.machines.values(),
        *series.prepared.values(),
        *(leg for legs in series.beside.values() for leg in legs),
    ]  # fmt: skip
    for row in held:
        row[:] = [row[a] for a, _, _ in between]


def join_parts(series: Series, lengths: Sequence[float], jobs: Collection[int] = ()) -> None:
    """Make one step of the last figures, those of its parts.

    Args:
        series: The figures; each list ends with one per part.
        lengths: The length of each part.
        jobs: The groups of Jobs, whose number is an average from the start.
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
        series.uneven, series.blind, series.hosts_billed, series.kept, series.beyond_kept,
        series.refused, series.serving, series.idle,
    ):  # fmt: skip
        for column in table.values():
            average(column)
    for column in series.ready:
        pick(column, longest)
    for p in jobs:
        average(series.paid[p])
    paid = (column for p, column in enumerate(series.paid) if p not in jobs)
    for column in (*paid, *series.hosts.values()):
        pick(column, max)
    for column in series.surplus.values():
        pick(column, math.fsum)
    for column in (*series.credits.values(), *series.capacity.values()):
        pick(column, lambda found: found[-1])
    for watched in series.watched.values():
        pick(watched, lambda found: max(found, key=lambda w: (w.asks - w.high, w.seen)))
    for table_of in (series.stands, series.units, series.machines, series.prepared):
        for stands in table_of.values():
            pick(stands, _busiest)
    for legs in series.beside.values():
        for leg in legs:
            pick(leg, lambda found: _together(found, even))


def _busiest(found: Sequence[Stand]) -> Stand:
    """Return the moment in which most instances were on their way or leaving, else the last."""
    return max(reversed(found), key=lambda s: s.starting + s.draining + s.waiting)


def _together(found: Sequence[Beside], weights: Sequence[float]) -> Beside:
    """Join shares of requests and the times these took."""
    share = math.fsum(w * one.share for w, one in zip(weights, found, strict=True))
    if share <= 0:
        return Beside(0.0, 0.0, 0.0, 0.0, 0.0)
    parts = [w * one.share / share for w, one in zip(weights, found, strict=True)]
    _, *others = zip(*found, strict=True)
    return Beside(share, *(math.sumprod(parts, column) for column in others))
