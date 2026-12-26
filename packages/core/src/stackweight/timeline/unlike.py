"""Waiting in one line for several CPUs when the work comes in very different sizes.

Scaling Erlang's queue by ``(1 + spread) / 2`` is exact for one server and for a queue that is
nearly full. In between it says too much: with four CPUs and one heavy request running, the quick
ones still have three and pass the heavy one by. What makes everybody wait is that several heavy
requests run at the same moment, so the number of CPUs they hold has to be followed.

:func:`line_for` does that. Work is split into quick and heavy pieces (:func:`split`), each taken
as exponential, and the state is the length of the line together with the number of CPUs that
heavy pieces hold. Above ``servers`` requests the chances of the next length follow from those of
the one before by a fixed matrix (Neuts, 1981), found by logarithmic reduction (Latouche and
Ramaswami, 1993). The line that a request leaves behind when its service begins is what came
while it waited, so the line's length also gives the wait's square and cube (Haji and Newell,
1971). Work that is steadier than exponential waits less: by the residual time of whatever frees
a CPU first when the line is short, by half of ``1 + spread`` when it is long, and in proportion
to the use in between (after Kimura, 1994).
"""

from __future__ import annotations

import cmath
import math
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from operator import mul
from typing import Final, NamedTuple

from stackweight.timeline.distribution import Gamma, Transform, gamma_share
from stackweight.timeline.queueing import erlang_c
from stackweight.timeline.uneven import phases

__all__ = ["Line", "Mix", "line_for", "longer", "split"]

type Matrix = list[list[float]]

_MOST: Final = 12
"""CPUs that are followed one by one; more are taken to gain as much over Erlang as these."""
_STEPS: Final = 20
"""Parts the use is divided into; between them the correction is interpolated."""
_FEWEST: Final = 1e-6


@dataclass(frozen=True, slots=True)
class Mix:
    """Quick and heavy work on the same servers.

    Attributes:
        heavy: The share of heavy pieces.
        times: How many times longer one takes than a quick one.
        second: The mean square of the work over that of two exponential kinds.
        third: The same of the mean cube.
    """

    heavy: float
    times: float
    second: float
    third: float


@dataclass(frozen=True, slots=True)
class Line:
    """The wait in a line, against that of the formula with one average and one spread.

    Attributes:
        chance: The chance of waiting, over Erlang's.
        mean: The average wait, over ``(1 + spread) / 2`` times that of Erlang's queue.
        scv: The squared coefficient of variation of the wait of those that wait.
        shape: The transform of that wait over its average; None for a gamma time.
    """

    chance: float
    mean: float
    scv: float
    shape: Transform | None


class _Figures(NamedTuple):
    """What is kept of a line; ``cube`` is the mean cube of the wait over that of its average."""

    chance: float
    mean: float
    scv: float
    cube: float


def split(work: Iterable[tuple[float, float, float]]) -> Mix | None:
    """Split work into quick and heavy pieces.

    Args:
        work: For each kind of piece: how many a second, the average size, and the squared
            coefficient of variation of the size.

    Returns:
        The two kinds, or None without any work.
    """
    kinds: list[tuple[float, float, float, float]] = []
    for rate, mean, spread in work:
        if rate <= 0 or mean <= 0:
            continue
        if spread > 1:
            starts, ends, _ = phases(spread)
            kinds += [
                (rate * share, mean / end, 2 * (mean / end) ** 2, 6 * (mean / end) ** 3)
                for share, end in zip(starts, ends, strict=True)
            ]
        else:
            square = (1 + spread) * mean * mean
            kinds.append((rate, mean, square, square * (1 + 2 * spread) * mean))
    if not kinds:
        return None
    kinds.sort(key=lambda k: k[1])
    count = sum(k[0] for k in kinds)
    whole = sum(k[0] * k[1] for k in kinds)
    # The two groups whose averages explain most of the difference between all sizes.
    best, cut = 0.0, 0
    few = small = quick = heavy = share = 0.0
    for n, (rate, mean, _, _) in enumerate(kinds[:-1], start=1):
        few, small = few + rate, small + rate * mean
        apart = (whole - small) / (count - few) - small / few
        if (explains := few * (count - few) * apart * apart) > best:
            best, cut = explains, n
            quick, heavy = small / few, (whole - small) / (count - few)
            share = 1 - few / count
    second = sum(k[0] * k[2] for k in kinds) / count
    third = sum(k[0] * k[3] for k in kinds) / count
    mean = whole / count
    if not cut or heavy < 1.01 * quick:
        return Mix(0.0, 1.0, _about(second / (2 * mean**2)), _about(third / (6 * mean**3)))
    share, times = _about(share), _about(heavy / quick)
    return Mix(
        min(share, 1 - _FEWEST),
        times,
        _about(second / 2 / ((1 - share) * quick**2 + share * (quick * times) ** 2)),
        _about(third / 6 / ((1 - share) * quick**3 + share * (quick * times) ** 3)),
    )


def _about(value: float) -> float:
    """Round to about 5%, so nearly equal mixes share one result."""
    return math.exp(round(math.log(max(value, 1e-9)) * 20) / 20)


def line_for(
    servers: int, mix: Mix, use: float, work: Iterable[tuple[float, float, float]] = ()
) -> Line:
    """Return the wait in one line for ``servers`` servers.

    Args:
        servers: The servers.
        mix: The work.
        use: The share of the servers in use.
        work: The kinds of work :func:`split` was given. A single server needs nothing else.
    """
    found = _between(servers, mix, use)
    shape = _behind_one(work, use) if servers == 1 else _short_and_long(found.scv, found.cube)
    return Line(found.chance, found.mean, found.scv, shape)


def longer(servers: int, mix: Mix, use: float) -> float:
    """Return the average wait alone (:class:`Line`)."""
    return _between(servers, mix, use).mean


def _behind_one(work: Iterable[tuple[float, float, float]], use: float) -> Transform | None:
    """Return the wait at a single server: exact (Pollaczek and Khinchine).

    Who waits does so for what is left of the work in service, and with the chance ``use`` for
    one more such time, and so on.
    """
    kinds = [(rate, mean, spread) for rate, mean, spread in work if rate > 0 and mean > 0]
    total = sum(rate * mean for rate, mean, _ in kinds)
    use = min(use, 0.999)
    if total <= 0 or use <= 0:
        return None
    left = sum(rate * mean * mean * (1 + spread) for rate, mean, spread in kinds) / 2 / total
    average = left / (1 - use)
    # Over the average wait: the size of each kind, and the part of the work it brings a second.
    parts = [
        (rate / total * average, Gamma(mean / average, spread * (mean / average) ** 2))
        for rate, mean, spread in kinds
    ]
    whole = [(rate, time.offset, time.transform()) for rate, time in parts]
    exp = cmath.exp

    def transform(s: complex) -> complex:
        ended = 0j
        for rate, offset, varies in whole:
            ended += rate * (1 - (varies(s) if varies is not None else exp(-s * offset)))
        rest = ended / s
        return (1 - use) * rest / (1 - use * rest)

    return transform


def _short_and_long(spread: float, cube: float) -> Transform | None:
    """Return a wait that is short behind quick work and long behind heavy work.

    Two exponential times with the square and the cube given; the average is 1. None when no two
    of them have such moments (Whitt, 1982).
    """
    second, third = (1 + spread) / 2, cube / 6
    if second <= 1 + 1e-6 or third <= second * second:
        return None
    both = (third - second) / (second - 1)
    root = math.sqrt(max(both * both / 4 - (both - second), 0.0))
    long, short = both / 2 + root, both / 2 - root
    if short <= 0 or short >= 1:
        return None
    share = (1 - short) / (long - short)
    return lambda s: share / (1 + s * long) + (1 - share) / (1 + s * short)


def _between(servers: int, mix: Mix, use: float) -> _Figures:
    place = min(max(use, 0.0), 1.0) * _STEPS
    low = min(int(place), _STEPS - 1)
    part = place - low
    fewer = min(servers, _MOST)
    first = _at(fewer, mix, max(low, 1))
    if part < 1e-9 or low == 0:
        return first
    second = _at(fewer, mix, low + 1)
    return _Figures(*(a + (b - a) * part for a, b in zip(first, second, strict=True)))


@lru_cache(maxsize=4096)
def _at(servers: int, mix: Mix, step: int) -> _Figures:
    use = min(step / _STEPS, 0.999)  # with nothing left to spare the two formulas agree
    lengths = _lengths(servers, mix, use)
    chance, first, second, third = lengths
    mean = (1 - mix.heavy) + mix.heavy * mix.times
    square = 2 * mix.second * ((1 - mix.heavy) + mix.heavy * mix.times**2)
    # Steadier work: Erlang's queue for the two kinds, made shorter.
    steady = min(mix.second, 1.0)
    shorter = mix.second + (1 - use) * (_first_free(servers, _about(steady)) - steady)
    waits = first * shorter
    erlang = erlang_c(servers, use)
    simple = erlang * square / mean / 2 / (servers * (1 - use))
    # The square and the cube, with the memoryless part (2 and 6 times the average) left as it is.
    above = max(second / (first * first) - 2, 0.0) * mix.third / mix.second**2
    squares = (2 + above) * waits * waits
    wider = squares / second * first / waits
    cubes = third * waits / first * wider * wider
    each = waits / chance
    return _Figures(
        chance / erlang,
        waits / simple,
        max(squares / chance / (each * each) - 1, 0.05),
        cubes / chance / each**3,
    )


@lru_cache(maxsize=256)
def _first_free(servers: int, second: float) -> float:
    """Return how long the first of ``servers`` pieces of work still takes, for steady work.

    All of them have been running for a while. The answer is a share of the time it would be if
    the work were exponential, and ``second`` tells how steady it is: ``(1 + spread) / 2``.
    """
    spread = 2 * min(second, 1.0) - 1
    if spread >= 0.99:
        return 1.0
    if spread <= 0.01:
        return servers / (servers + 1)
    top = 1 + 12 * math.sqrt(spread)
    total = 0.0
    for n in range(200):
        x = (n + 0.5) * top / 200
        left = 1 - gamma_share(1 + spread, spread * (1 + spread), x)
        left -= x * (1 - gamma_share(1.0, spread, x))
        total += max(left, 0.0) ** servers
    return servers * total * top / 200


def _lengths(servers: int, mix: Mix, use: float) -> tuple[float, float, float, float]:
    """Return the chance of waiting and the average, square and cube of the wait.

    Times are multiples of a quick piece, which are exponential here, as are the heavy ones.
    """
    p, quick, heavy = mix.heavy, 1.0, 1 / mix.times
    coming = use * servers / ((1 - p) + p * mix.times)
    kinds = range(servers + 1)
    leaving = [(servers - h) * quick + h * heavy for h in kinds]
    # With a line, whoever ends is followed by the first in it, quick or heavy.
    down = _square(servers + 1)
    for h in kinds:
        down[h][h] = (servers - h) * quick * (1 - p) + h * heavy * p
        if h < servers:
            down[h][h + 1] = (servers - h) * quick * p
        if h > 0:
            down[h][h - 1] = h * heavy * (1 - p)
    ratio = _ratio(down, leaving, coming)
    # Without a line: from the full servers down to the empty ones, what each number needs of
    # the one below it.
    following, back, factors = ratio, down, []
    for n in range(servers, 0, -1):
        returned = _times(following, back)
        balance = [
            [
                (coming + (n - h) * quick + h * heavy) * (h == k) - returned[h][k]
                for k in range(n + 1)
            ]
            for h in range(n + 1)
        ]
        up = [
            [coming * ((1 - p) * (k == h) + p * (k == h + 1)) for k in range(n + 1)]
            for h in range(n)
        ]
        following = _times(up, _solved(balance, _unit(n + 1)))
        factors.append(following)
        back = [
            [(n - h) * quick * (k == h) + h * heavy * (k == h - 1) for k in range(n)]
            for h in range(n + 1)
        ]
    chances, total = [[1.0]], 1.0
    for factor in reversed(factors):
        chances = _times(chances, factor)
        total += sum(chances[0])
    total -= sum(chances[0])
    # Sums over all lengths of the line: of the chances, and of their factorial moments.
    rest = [[(h == k) - ratio[h][k] for k in kinds] for h in kinds]
    after = _solved(rest, [[1.0] for _ in kinds])
    moments: list[float] = []
    for n in range(4):
        moments.append(math.factorial(n) * _times(chances, after)[0][0])
        after = _solved(rest, after)
        chances = _times(chances, ratio)
    total += moments[0]
    chance, first, second, third = (m / total / coming**n for n, m in enumerate(moments))
    return chance, first, second, third


def _ratio(down: Matrix, leaving: list[float], coming: float) -> Matrix:
    """Return the matrix that leads from the chances of one length of the line to the next."""
    size = len(leaving)
    up = [[coming / (coming + leaving[i]) * (i == j) for j in range(size)] for i in range(size)]
    low = [[x / (coming + leaving[i]) for x in row] for i, row in enumerate(down)]
    reached, still = low, up
    for _ in range(40):
        both = _plus(_times(up, low), _times(low, up))
        stay = [[(i == j) - both[i][j] for j in range(size)] for i in range(size)]
        beside = [
            a + b for a, b in zip(_times(up, up), _times(low, low), strict=True)
        ]  # solve for both at once
        found = _solved(stay, beside)
        up, low = [r[:size] for r in found], [r[size:] for r in found]
        more = _times(still, low)
        reached, still = _plus(reached, more), _times(still, up)
        if max(map(max, more)) < 1e-12:
            break
    balance = [
        [(coming + leaving[i]) * (i == j) - coming * reached[i][j] for j in range(size)]
        for i in range(size)
    ]
    return [[coming * x for x in row] for row in _solved(balance, _unit(size))]


def _square(size: int) -> Matrix:
    return [[0.0] * size for _ in range(size)]


def _unit(size: int) -> Matrix:
    return [[float(i == j) for j in range(size)] for i in range(size)]


def _plus(a: Matrix, b: Matrix) -> Matrix:
    return [[x + y for x, y in zip(r, s, strict=True)] for r, s in zip(a, b, strict=True)]


def _times(a: Matrix, b: Matrix) -> Matrix:
    turned = list(zip(*b, strict=True))
    return [[sum(map(mul, row, column)) for column in turned] for row in a]


def _solved(a: Matrix, b: Matrix) -> Matrix:
    """Return ``x`` with ``a x = b``; the matrices here need no pivoting."""
    rows = [[*left, *right] for left, right in zip(a, b, strict=True)]
    size = len(rows)
    for i in range(size):
        scale = 1 / rows[i][i]
        rows[i] = own = [x * scale for x in rows[i]]
        for k in range(size):
            if k != i and (factor := rows[k][i]):
                rows[k] = [x - factor * y for x, y in zip(rows[k], own, strict=True)]
    return [row[size:] for row in rows]
