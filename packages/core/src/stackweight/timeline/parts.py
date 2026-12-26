"""Actions whose requests go to several groups: who gets how many now, and all of them as one.

The simulation follows one action per group (:mod:`stackweight.load.parts`). Two things tie them
together. A balancer hands out the requests of all of them by its rule, again at every step while
groups grow or fail (:class:`Division`). And whoever makes the requests sees one action, whose
response time is that of a mix (:func:`joined`): with 90% at 20 ms and 10% at 400 ms, one request
in twenty takes longer than 400 ms, which is no average of two 95th percentiles.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Final

from stackweight.load.balancers.model import Pick, live_shares
from stackweight.timeline.distribution import OneOf, Part, time_quantiles
from stackweight.timeline.model import ActionModel, LoadModel

__all__ = ["Division", "Shown", "Split", "joined", "mixed_quantiles", "one_of", "parts_of", "shown"]

_LEVELS: Final = (0.5, 0.95, 0.99)
_GRID: Final = (
    *(n / 50 for n in range(1, 45)),
    *(0.9, 0.92, 0.94, 0.95, 0.96, 0.97, 0.98, 0.985, 0.99, 0.993, 0.995, 0.997),
    *(0.998, 0.999, 0.9995, 0.9999),
)


def parts_of(model: LoadModel) -> dict[str, tuple[int, ...]]:
    """Return the actions that are in parts, with the positions of the parts, copies included."""
    out: dict[str, list[int]] = {}
    for i, action in enumerate(model.actions):
        if action.part is not None:
            out.setdefault(action.part.action, []).append(i)
    return {
        name: tuple(found)
        for name, found in out.items()
        if len(found) > 1 or model.actions[found[0]].name != name
    }


class Division:
    """Divides the requests of the actions in parts by what the balancers' rules say now."""

    def __init__(self, model: LoadModel) -> None:
        """Find the actions whose shares can change."""
        self.actions = model.actions
        self.groups: list[tuple[int, ...]] = []
        self.notices: list[tuple[float | None, ...]] = []
        for found in parts_of(model).values():
            asked = tuple(i for i in found if not model.actions[i].is_aside)
            picks = [p for i in asked for p in _picks(model.actions[i])]
            if len(asked) > 1 and any(p.fails_over or p.counted for p in picks):
                self.groups.append(asked)
                self.notices.append(tuple(_notices(model.actions[i]) for i in asked))

    def divide(
        self,
        base: list[float],
        down: Callable[[int, float | None], bool],
        ready: Sequence[float],
    ) -> None:
        """Change ``base``, the new requests a second by action, to the shares of this moment.

        Args:
            base: Requests a second in the shares there are at the start; changed in place.
            down: Whether it has been noticed that a pool has no healthy instance: by the pool,
                and the seconds that takes where the balancer's rule says so.
            ready: The instances of each pool.
        """
        for group, notices in zip(self.groups, self.notices, strict=True):
            handlers = [self.actions[i].handler for i in group]
            shares = live_shares(
                [_picks(self.actions[i]) for i in group],
                [h < 0 or not down(h, late) for h, late in zip(handlers, notices, strict=True)],
                [ready[h] if h >= 0 else 1.0 for h in handlers],
            )
            total = math.fsum(base[i] for i in group)
            for i, share in zip(group, shares, strict=True):
                base[i] = total * share


def _notices(action: ActionModel) -> float | None:
    """Return after how long callers go elsewhere, by the innermost rule that says it."""
    known = [p.notices for p in _picks(action) if p.fails_over]
    return next((n for n in reversed(known) if n is not None), None)


def _picks(action: ActionModel) -> tuple[Pick, ...]:
    return action.part.picks if action.part is not None else ()


@dataclass(slots=True)
class Split:
    """What the join needs of a part at every step, beside what every action has."""

    kept: list[float] = field(default_factory=list)
    variance: list[float] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Shown:
    """One action as people see it, with its figures per step.

    Attributes:
        name: Its name.
        external: Whether clients wait for it.
        members: The positions of what it is made of in the model: itself, or its parts.
        figures: Offered, attempts, served, errors, mean, p50, p95 and p99, as in
            :attr:`~stackweight.timeline.simulate.Series.by_action`.
    """

    name: str
    external: bool
    members: tuple[int, ...]
    figures: tuple[list[float], ...]


def joined(
    figures: Sequence[tuple[list[float], ...]],
    split: Mapping[int, Split],
    members: Sequence[int],
    retries: int,
) -> tuple[list[float], ...]:
    """Return the figures of an action from those of its parts, step by step."""
    parts = [figures[i] for i in members]
    if len(parts) == 1:
        return parts[0]
    steps = range(len(parts[0][0]))
    out: tuple[list[float], ...] = tuple([] for _ in parts[0])
    cache: dict[tuple[float, ...], list[float]] = {}
    for n in steps:
        offered, attempts, served = (math.fsum(p[k][n] for p in parts) for k in range(3))
        kept = math.fsum(p[1][n] * split[i].kept[n] for p, i in zip(parts, members, strict=True))
        failing = (1 - kept / attempts) ** (retries + 1) if attempts > 0 else 0.0
        failing = max(failing, 0.0) if failing > 1e-12 else 0.0
        weights = [p[2][n] for p in parts]
        if math.fsum(weights) <= 0:
            weights = [p[1][n] for p in parts]
        total = math.fsum(weights)
        shares = [w / total for w in weights] if total > 0 else [1 / len(parts)] * len(parts)
        mean = math.fsum(s * p[4][n] for s, p in zip(shares, parts, strict=True))
        key = tuple(
            float(f"{x:.6g}")
            for s, p, i in zip(shares, parts, members, strict=True)
            for x in (s, p[4][n], split[i].variance[n], p[5][n], p[6][n], p[7][n])
        )
        found = cache.get(key)
        if found is None:
            found = cache[key] = mixed_quantiles(
                [
                    (key[k], key[k + 1], key[k + 2], key[k + 3 : k + 6])
                    for k in range(0, len(key), 6)
                ],
                _LEVELS,
            )
        for column, value in zip(
            out, (offered, attempts, served, failing, mean, *found), strict=True
        ):
            column.append(value)
    return out


@lru_cache(maxsize=2048)
def _curve(mean: float, variance: float, known: tuple[float, ...]) -> tuple[float, ...]:
    """Return the times on :data:`_GRID` of a part of which three percentiles are known.

    The curve through the average and the variance is stretched so that it meets them.
    """
    fitted = time_quantiles(mean, variance, _GRID)
    anchors = time_quantiles(mean, variance, _LEVELS)
    ratios = [k / a if a > 0 else 1.0 for k, a in zip(known, anchors, strict=True)]
    places = [-math.log(1 - level) for level in _LEVELS]
    out: list[float] = []
    last = 0.0
    for level, time in zip(_GRID, fitted, strict=True):
        place = -math.log(1 - level)
        if place <= places[0]:
            ratio = ratios[0]
        elif place >= places[2]:
            ratio = ratios[2]
        else:
            k = 0 if place < places[1] else 1
            share = (place - places[k]) / (places[k + 1] - places[k])
            ratio = ratios[k] + share * (ratios[k + 1] - ratios[k])
        last = max(last, time * ratio)
        out.append(last)
    return tuple(out)


def _within(curve: Sequence[float], time: float) -> float:
    """Return the share of a part's answers that take no longer than ``time``."""
    k = bisect_left(curve, time)
    if k == 0:
        return _GRID[0] * time / curve[0] if curve[0] > 0 else _GRID[0]
    if k == len(curve):
        beyond = time / curve[-1] - 1 if curve[-1] > 0 else 1.0
        return 1 - (1 - _GRID[-1]) * math.exp(-10 * beyond)
    low, high = curve[k - 1], curve[k]
    share = (time - low) / (high - low) if high > low else 1.0
    return _GRID[k - 1] + share * (_GRID[k] - _GRID[k - 1])


def mixed_quantiles(
    parts: Sequence[tuple[float, float, float, tuple[float, ...]]], levels: Sequence[float]
) -> list[float]:
    """Return the percentiles of answers of which each comes from one of several parts.

    Args:
        parts: The share, average, variance and the three known percentiles of each.
        levels: The shares of the answers to be within, out of 0.5, 0.95 and 0.99.
    """
    used = [p for p in parts if p[0] > 1e-9]
    if len(used) < 2:
        return list((used or parts)[0][3])
    curves = [(share, _curve(mean, variance, known)) for share, mean, variance, known in used]
    out: list[float] = []
    for level in levels:
        known = [p[3][_LEVELS.index(level)] for p in used]
        low, high = min(known), max(known)  # a mix is never outside its parts
        while high - low > 1e-4 * high:
            middle = (low + high) / 2
            if sum(share * _within(curve, middle) for share, curve in curves) < level:
                low = middle
            else:
                high = middle
        out.append(high)
    return out


def one_of(parts: Sequence[tuple[float, Part]]) -> Part:
    """Return the time of a request that goes to one of several groups, by their shares."""
    total = math.fsum(share for share, _ in parts)
    return OneOf(tuple((share / total, part) for share, part in parts if share > 0))


def shown(
    model: LoadModel, figures: Sequence[tuple[list[float], ...]], split: Mapping[int, Split]
) -> list[Shown]:
    """Return every action once, its parts joined, without copies and what goes to nothing."""
    groups = parts_of(model)
    out: list[Shown] = []
    seen: set[str] = set()
    for i, action in enumerate(model.actions):
        name = action.label
        if name in seen:
            continue
        seen.add(name)
        members = groups.get(name, (i,))
        asked = tuple(m for m in members if not model.actions[m].is_aside) or members
        columns = joined(figures, split, asked, model.clients.retries)
        out.append(Shown(name, action.external, members, columns))
    return out
