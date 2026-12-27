"""Percentiles of a time that is the sum of several random parts.

A request's response time adds up waits, CPU time and answers from other services, each with
its own spread. Averages add; percentiles do not. Each part here knows its Laplace transform,
the transform of a sum of independent parts is their product, and the Euler method of Abate and
Whitt (1995) turns the product back into the distribution, from which :func:`percentiles` are
read. No simulation and no numerical grid is needed.

:func:`fitted_percentile` is the quick form used for every step of a simulation: a gamma
distribution with the same average and variance.
"""

from __future__ import annotations

import cmath
import math
from collections.abc import Callable, Sequence
from functools import lru_cache, partial
from operator import mul
from statistics import NormalDist
from typing import Final, NamedTuple, Protocol

from stackweight.timeline.roots import between

__all__ = [
    "Delayed",
    "Fixed",
    "Gamma",
    "Mixed",
    "OneOf",
    "Part",
    "Sum",
    "Transform",
    "fitted_percentile",
    "gamma_quantile",
    "gamma_quantiles",
    "gamma_share",
    "mixed_quantiles",
    "percentiles",
    "slowest",
    "survival",
    "time_quantiles",
]

_EULER_TERMS: Final = 15
_EULER_AVERAGE: Final = 11
_BINOMIAL: Final = tuple(math.comb(_EULER_AVERAGE, k) / 2**_EULER_AVERAGE for k in range(12))
_A: Final = 18.4
_EULER_STEPS: Final = tuple(
    (k, (-1) ** k, k * math.pi) for k in range(1, _EULER_TERMS + _EULER_AVERAGE + 1)
)
"""Each term's number, sign and angle."""
_WAVES: Final = 160
_STEPS: Final = 160
"""Cosines, and steps, that the time of the slowest of several parts is worked out with."""
_TAIL: Final = 10.0
"""Standard deviations above its average after which a part has ended."""


type Transform = Callable[[complex], complex]


class Part(Protocol):
    """One random part of a time."""

    @property
    def mean(self) -> float:
        """The average."""
        ...

    @property
    def variance(self) -> float:
        """The variance."""
        ...

    @property
    def offset(self) -> float:
        """The least it can be; :meth:`transform` leaves it out."""
        ...

    def transform(self) -> Transform | None:
        """Return the Laplace transform of the part above its offset, ``None`` when it is 1.

        Reading one percentile takes hundreds of points of it, so what does not depend on the
        point is worked out here, once.
        """
        ...


class Fixed(NamedTuple):
    """A time that never varies."""

    value: float

    @property
    def mean(self) -> float:
        """The value."""
        return self.value

    @property
    def variance(self) -> float:
        """Zero."""
        return 0.0

    @property
    def offset(self) -> float:
        """The value."""
        return self.value

    def transform(self) -> Transform | None:
        """Return ``None``: nothing is left above the offset."""
        return None


class Gamma(NamedTuple):
    """A gamma time with an average and a variance; exponential when they match."""

    average: float
    spread: float

    @property
    def mean(self) -> float:
        """The average."""
        return self.average

    @property
    def variance(self) -> float:
        """The variance."""
        return self.spread

    @property
    def offset(self) -> float:
        """The average when there is no spread, else zero."""
        return self.average if self._rigid else 0.0

    @property
    def _rigid(self) -> bool:
        return self.spread <= 1e-6 * self.average * self.average

    def transform(self) -> Transform | None:
        """Return ``(1 + s * scale) ** -shape``."""
        if self._rigid or self.average <= 0:
            return None
        scale = self.spread / self.average
        power = -self.average / scale
        exp, log = cmath.exp, cmath.log
        return lambda s: exp(power * log(1 + s * scale))


class Delayed(NamedTuple):
    """A wait: none, or an exponential time (:class:`~stackweight.timeline.queueing.Wait`).

    With another ``spread`` (squared coefficient of variation) those that wait do so for a gamma
    time. When more is known about it, ``shape`` is the transform of that time over its average.
    """

    chance: float
    mean_if_waiting: float
    spread: float = 1.0
    shape: Transform | None = None

    @property
    def mean(self) -> float:
        """The average over everyone."""
        return self.chance * self.mean_if_waiting

    @property
    def variance(self) -> float:
        """The variance over everyone."""
        m = self.mean_if_waiting
        return (1 + self.spread) * self.chance * m * m - (self.chance * m) ** 2

    @property
    def offset(self) -> float:
        """Zero."""
        return 0.0

    def transform(self) -> Transform | None:
        """Return the transform of the mixture."""
        chance, mean, none = self.chance, self.mean_if_waiting, 1 - self.chance
        if self.shape is not None and mean > 0:
            return _sometimes(self.shape, chance, mean)
        if self.spread == 1.0 or mean <= 0:
            return lambda s: none + chance / (1 + s * mean)
        waited = Gamma(mean, self.spread * mean * mean).transform()
        if waited is None:
            return lambda s: none + chance * cmath.exp(-s * mean)
        return lambda s: none + chance * waited(s)


class Sum(NamedTuple):
    """Several parts one after the other."""

    parts: tuple[Part, ...]

    @property
    def mean(self) -> float:
        """The sum of the averages."""
        return sum(p.mean for p in self.parts)

    @property
    def variance(self) -> float:
        """The sum of the variances."""
        return sum(p.variance for p in self.parts)

    @property
    def offset(self) -> float:
        """The sum of the offsets."""
        return sum(p.offset for p in self.parts)

    def transform(self) -> Transform | None:
        """Return the product of the transforms."""
        found = [t for part in self.parts if (t := part.transform()) is not None]
        if len(found) < 2:
            return found[0] if found else None
        first, *others = found

        def product(s: complex) -> complex:
            out = first(s)
            for other in others:
                out *= other(s)
            return out

        return product


class Mixed(NamedTuple):
    """A part that only some requests take."""

    share: float
    part: Part

    @property
    def mean(self) -> float:
        """The average over every request."""
        return self.share * self.part.mean

    @property
    def variance(self) -> float:
        """The variance over every request."""
        mean = self.part.mean
        return self.share * (self.part.variance + mean * mean) - (self.share * mean) ** 2

    @property
    def offset(self) -> float:
        """Zero, as some requests skip it."""
        return self.part.offset if self.share >= 1 else 0.0

    def transform(self) -> Transform | None:
        """Return the transform of the mixture."""
        inner, share, none = self.part.transform(), self.share, 1 - self.share
        if share >= 1:
            return inner
        offset, exp = self.part.offset, cmath.exp
        if inner is None:
            return lambda s: none + share * exp(-s * offset)
        if offset == 0:
            return lambda s: none + share * inner(s)
        return lambda s: none + share * (inner(s) * exp(-s * offset))


class OneOf(NamedTuple):
    """One of several parts, each with the share of requests that take it; they add up to 1."""

    parts: tuple[tuple[float, Part], ...]

    @property
    def mean(self) -> float:
        """The average over every request."""
        return math.fsum(share * part.mean for share, part in self.parts)

    @property
    def variance(self) -> float:
        """The variance over every request."""
        square = math.fsum(s * (p.variance + p.mean * p.mean) for s, p in self.parts)
        return max(square - self.mean**2, 0.0)

    @property
    def offset(self) -> float:
        """The least of the parts' offsets."""
        return min(part.offset for _, part in self.parts)

    def transform(self) -> Transform | None:
        """Return the transform of the mixture above its offset."""
        first, exp = self.offset, cmath.exp
        inside = [(s, p.offset - first, p.transform() or _one) for s, p in self.parts]
        return lambda s: sum(share * exp(-s * over) * f(s) for share, over, f in inside)


def _one(_s: complex) -> complex:
    return 1 + 0j


def _distribution(transform: Transform, time: float) -> float:
    """Return the chance that a part above its offset is at most ``time`` (Euler method)."""
    if time <= 0:
        return 0.0
    half = _A / (2 * time)
    total = 0.5 * (transform(complex(half, 0)) / half).real
    sums: list[float] = []
    for k, sign, angle in _EULER_STEPS:
        s = complex(half, angle / time)
        total += sign * (transform(s) / s).real
        if k >= _EULER_TERMS:
            sums.append(total)
    value = math.exp(_A / 2) / time * sum(b * p for b, p in zip(_BINOMIAL, sums, strict=True))
    return min(1.0, max(0.0, value))


def survival(part: Part, time: float) -> float:
    """Return the chance that ``part`` takes longer than ``time``."""
    return _survival(part.transform() or _one, part.offset, part.variance, time)


def _survival(transform: Transform, offset: float, variance: float, time: float) -> float:
    above = time - offset
    if above <= 0:
        return 1.0
    if variance <= 0:
        return 0.0
    return 1.0 - _distribution(transform, above)


def percentiles(part: Part, levels: Sequence[float]) -> list[float]:
    """Return the times that the given shares of requests stay within.

    Args:
        part: The time, usually a :class:`Sum`.
        levels: Shares such as 0.5, 0.95 and 0.99.
    """
    spread = part.variance
    if spread <= 1e-12 * max(part.mean, 1e-12) ** 2:
        return [part.mean for _ in levels]
    transform = part.transform() or _one
    out: list[float] = []
    for level in levels:
        guess = max(fitted_percentile(part.mean, spread, level, part.offset) - part.offset, 1e-9)
        out.append(part.offset + _time_within(transform, level, guess))
    return out


def _time_within(transform: Transform, level: float, guess: float) -> float:
    """Return the time that ``level`` of a part above its offset stays within, by halving.

    Each look at the distribution takes hundreds of steps. So a quicker search comes first, and the
    halving only looks where that did not tell the side already.
    """
    under, over = 0.0, math.inf  # the closest times known to be too short, and long enough

    def beyond(time: float) -> float:
        nonlocal under, over
        found = _distribution(transform, time) - level
        if found >= 0:
            over = min(over, time)
        else:
            under = max(under, time)
        return found

    low, high = 0.0, guess
    for _ in range(60):
        if beyond(high) >= 0:
            break
        low, high = high, high * 1.6
    between(beyond, low or high / 2, high, 2e-5)
    for _ in range(26):
        middle = (low + high) / 2
        if middle >= over or (middle > under and beyond(middle) >= 0):
            high = middle
        else:
            low = middle
        if high - low <= 1e-4 * high:
            break
    return high


def _lower_gamma(shape: float, x: float, close: float = 1e-12) -> float:
    """Return the regularised lower incomplete gamma function, right to about ``close``."""
    if x <= 0:
        return 0.0
    scale = math.exp(-x + shape * math.log(x) - math.lgamma(shape))
    # Beyond the average the terms fall off faster than a geometric series: far out nothing is left.
    if abs(x - shape) > 1 and scale < 1e-15 * abs(x - shape):
        return float(x > shape)
    if x < shape + 1:
        term = total = 1 / shape
        n = shape
        for _ in range(500):
            n += 1
            term *= x / n
            total += term
            if term < total * close:
                break
        return min(1.0, total * scale)
    b = x + 1 - shape
    c = 1e300
    d = 1 / b
    h = d
    for i in range(1, 500):
        an = -i * (i - shape)
        b += 2
        d = an * d + b
        d = 1 / (d if abs(d) > 1e-300 else 1e-300)
        c = b + an / c
        c = c if abs(c) > 1e-300 else 1e-300
        step = d * c
        h *= step
        if abs(step - 1) < close:
            break
    return 1 - scale * h


@lru_cache(maxsize=4096)
def _gamma_factor(shape_step: int, level: float) -> float:
    """Return the quantile over the average, for a shape on a logarithmic grid."""
    shape = math.exp(shape_step / 40)
    low, high = 0.0, max(4 * shape, 40.0)
    while _lower_gamma(shape, high) < level:
        high *= 2
    for _ in range(60):
        middle = (low + high) / 2
        if _lower_gamma(shape, middle) < level:
            low = middle
        else:
            high = middle
    return high / shape


def gamma_quantiles(mean: float, variance: float, levels: Sequence[float]) -> list[float]:
    """Return quantiles of a gamma time with this average and variance."""
    if mean <= 0:
        return [0.0] * len(levels)
    if variance <= 1e-6 * mean * mean:
        return [mean] * len(levels)
    shape = min(max(mean * mean / variance, 0.02), 1e6)
    position = 40 * math.log(shape)
    low = math.floor(position)
    share = position - low
    out: list[float] = []
    for level in levels:
        first = _gamma_factor(low, level)
        if share >= 1e-9:
            first += share * (_gamma_factor(low + 1, level) - first)
        out.append(mean * first)
    return out


def time_quantiles(mean: float, variance: float, levels: Sequence[float]) -> list[float]:
    """Return quantiles of a response time of which only the average and the variance are known.

    It is a gamma time while the variation is that of an exponential one or less. Times that
    vary more come from uneven work on a shared CPU. Against :class:`~stackweight.timeline.
    sharing.Shared` a gamma time is then too low in the middle and too high at the top, and a
    lognormal one the other way round; a third of the way between them both fit.
    """
    found = gamma_quantiles(mean, variance, levels)
    uneven = variance / (mean * mean) - 1 if mean > 0 else 0.0
    if uneven <= 0:
        return found
    share = min(uneven, 1.0) / 3
    width = math.log(2 + uneven)
    return [
        gamma ** (1 - share)
        * (mean * math.exp(_normal_quantile(level) * math.sqrt(width) - width / 2)) ** share
        for gamma, level in zip(found, levels, strict=True)
    ]


@lru_cache(maxsize=64)
def _normal_quantile(level: float) -> float:
    return NormalDist().inv_cdf(level)


def gamma_quantile(mean: float, variance: float, level: float) -> float:
    """Return the ``level`` quantile of a gamma time with this average and variance."""
    return gamma_quantiles(mean, variance, (level,))[0]


def gamma_share(mean: float, variance: float, limit: float) -> float:
    """Return the share of a gamma time with this average and variance that is within limit."""
    if mean <= 0 or variance <= 0:
        return 1.0 if mean <= limit else 0.0
    return _lower_gamma(mean * mean / variance, limit * mean / variance)


def _beyond(parts: Sequence[tuple[float, float, float]], level: float, limit: float) -> float:
    """Return how much more than ``level`` of a time that is one of several is within a limit."""
    within = -level
    for n, mean, variance in parts:
        if mean <= 0 or variance <= 0:
            within += n * gamma_share(mean, variance, limit)
        else:  # the quantile is looked for to a thousandth
            within += n * _lower_gamma(mean * mean / variance, limit * mean / variance, 1e-9)
    return within


def mixed_quantiles(
    parts: Sequence[tuple[float, float, float]], levels: Sequence[float]
) -> list[float]:
    """Return quantiles of a time that is one of several gamma times.

    Args:
        parts: The share of the requests that take each, its average and its variance.
        levels: Shares such as 0.5, 0.95 and 0.99.
    """
    out: list[float] = []
    for level in levels:
        ends = [gamma_quantile(mean, variance, level) for _, mean, variance in parts]
        low, high = max(min(ends), 1e-12), max(ends)
        if high - low > 1e-3 * high:
            _, high = between(partial(_beyond, parts, level), low, high, 1e-3)
        out.append(high)
    return out


def fitted_percentile(mean: float, variance: float, level: float, offset: float = 0.0) -> float:
    """Return a percentile of a gamma time above ``offset`` with this average and variance."""
    return offset + gamma_quantile(max(mean - offset, 0.0), variance, level)


@lru_cache(maxsize=1)
def _waves() -> tuple[tuple[float, ...], ...]:
    """Return each cosine of :func:`_exceeds` at the middle of each step."""
    return tuple(
        tuple(math.cos(k * math.pi * (n + 0.5) / _STEPS) for k in range(1, _WAVES + 1))
        for n in range(_STEPS)
    )


def _exceeds(part: Part, first: float, span: float) -> list[float]:
    """Return the chance that a part takes longer than each moment of a span.

    The transform along the imaginary axis gives the cosines that this chance is made of (Fang and
    Oosterlee, 2008), so all moments share one evaluation for each. They are damped a little
    (Lanczos), as a chance that jumps would make them overshoot.

    Args:
        part: The part.
        first: Where the span begins; the part takes no less.
        span: Its length, after which next to nothing is left.
    """
    transform = part.transform() if part.variance > 0 else None
    over, width = part.offset - first, span / _STEPS
    if transform is None:
        return [1.0 if (n + 0.5) * width < over else 0.0 for n in range(_STEPS)]
    levels: list[float] = []
    for k in range(1, _WAVES + 1):
        angle = k * math.pi / span
        value = transform(complex(0.0, angle))
        if over > 0:
            value *= cmath.exp(complex(0.0, -angle * over))
        damp = math.pi * k / (_WAVES + 1)
        levels.append(-2 * value.imag / (angle * span) * math.sin(damp) / damp)
    average = (part.mean - first) / span
    return [min(max(average + sum(map(mul, levels, row)), 0.0), 1.0) for row in _waves()]


def slowest(parts: Sequence[Part]) -> Part:
    """Return the time until the slowest of several parts that run side by side is done.

    The averages of the largest value and of its square are integrated from the product of
    the parts' distributions, and a gamma time with that average and variance stands in for
    it.
    """
    if len(parts) == 1:
        return parts[0]
    top = max(p.mean + _TAIL * math.sqrt(p.variance) for p in parts)
    if top <= 0 or all(p.variance <= 0 for p in parts):
        return Fixed(max((p.mean for p in parts), default=0.0))
    first, least = min(p.offset for p in parts), max(p.offset for p in parts)
    span = top - first
    if span <= 0:
        return Fixed(top)
    within = [1.0] * _STEPS
    for part in parts:
        above = _exceeds(part, first, span)
        within = [w * (1.0 - a) for w, a in zip(within, above, strict=True)]
    width = span / _STEPS
    mean = width * math.fsum(1.0 - w for w in within)
    square = width * width * math.fsum((2 * n + 1) * (1.0 - w) for n, w in enumerate(within))
    longer = max(first + mean - least, 0.0)
    return Sum((Fixed(least), Gamma(longer, max(square - mean * mean, 0.0))))


def _sometimes(shape: Transform, chance: float, mean: float) -> Transform:
    """Return the transform of a time ``mean`` times as long as ``shape``'s, by chance, or else 0."""
    return lambda s: 1 - chance + chance * shape(s * mean)

