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
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Final, Protocol

__all__ = [
    "Delayed",
    "Fixed",
    "Gamma",
    "Mixed",
    "Part",
    "Sum",
    "fitted_percentile",
    "gamma_quantile",
    "gamma_share",
    "percentiles",
    "slowest",
    "survival",
]

_EULER_TERMS: Final = 15
_EULER_AVERAGE: Final = 11
_BINOMIAL: Final = tuple(math.comb(_EULER_AVERAGE, k) / 2**_EULER_AVERAGE for k in range(12))
_A: Final = 18.4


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

    def transform(self, s: complex) -> complex:
        """Return the Laplace transform of the part above its offset."""
        ...


@dataclass(frozen=True, slots=True)
class Fixed:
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

    def transform(self, s: complex) -> complex:
        """Return 1: nothing is left above the offset."""
        return 1 + 0j


@dataclass(frozen=True, slots=True)
class Gamma:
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

    def transform(self, s: complex) -> complex:
        """Return ``(1 + s * scale) ** -shape``."""
        if self._rigid or self.average <= 0:
            return 1 + 0j
        scale = self.spread / self.average
        return cmath.exp(-self.average / scale * cmath.log(1 + s * scale))


@dataclass(frozen=True, slots=True)
class Delayed:
    """A wait: none, or an exponential time (:class:`~stackweight.timeline.queueing.Wait`)."""

    chance: float
    mean_if_waiting: float

    @property
    def mean(self) -> float:
        """The average over everyone."""
        return self.chance * self.mean_if_waiting

    @property
    def variance(self) -> float:
        """The variance over everyone."""
        m = self.mean_if_waiting
        return 2 * self.chance * m * m - (self.chance * m) ** 2

    @property
    def offset(self) -> float:
        """Zero."""
        return 0.0

    def transform(self, s: complex) -> complex:
        """Return the transform of the mixture."""
        return 1 - self.chance + self.chance / (1 + s * self.mean_if_waiting)


@dataclass(frozen=True, slots=True)
class Sum:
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

    def transform(self, s: complex) -> complex:
        """Return the product of the transforms."""
        out = 1 + 0j
        for part in self.parts:
            out *= part.transform(s)
        return out


@dataclass(frozen=True, slots=True)
class Mixed:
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

    def transform(self, s: complex) -> complex:
        """Return the transform of the mixture."""
        if self.share >= 1:
            return self.part.transform(s)
        inner = self.part.transform(s) * cmath.exp(-s * self.part.offset)
        return 1 - self.share + self.share * inner


def _distribution(part: Part, time: float) -> float:
    """Return the chance that the part above its offset is at most ``time`` (Euler method)."""
    if time <= 0:
        return 0.0
    half = _A / (2 * time)
    total = 0.5 * (part.transform(complex(half, 0)) / half).real
    partial: list[float] = []
    for k in range(1, _EULER_TERMS + _EULER_AVERAGE + 1):
        s = complex(half, k * math.pi / time)
        total += (-1) ** k * (part.transform(s) / s).real
        if k >= _EULER_TERMS:
            partial.append(total)
    value = math.exp(_A / 2) / time * sum(b * p for b, p in zip(_BINOMIAL, partial, strict=True))
    return min(1.0, max(0.0, value))


def survival(part: Part, time: float) -> float:
    """Return the chance that ``part`` takes longer than ``time``."""
    above = time - part.offset
    if above <= 0:
        return 1.0
    if part.variance <= 0:
        return 0.0
    return 1.0 - _distribution(part, above)


def percentiles(part: Part, levels: Sequence[float]) -> list[float]:
    """Return the times that the given shares of requests stay within.

    Args:
        part: The time, usually a :class:`Sum`.
        levels: Shares such as 0.5, 0.95 and 0.99.
    """
    spread = part.variance
    if spread <= 1e-12 * max(part.mean, 1e-12) ** 2:
        return [part.mean for _ in levels]
    out: list[float] = []
    for level in levels:
        guess = max(fitted_percentile(part.mean, spread, level, part.offset) - part.offset, 1e-9)
        low, high = 0.0, guess
        for _ in range(60):
            if _distribution(part, high) >= level:
                break
            low, high = high, high * 1.6
        for _ in range(26):
            middle = (low + high) / 2
            if _distribution(part, middle) >= level:
                high = middle
            else:
                low = middle
            if high - low <= 1e-4 * high:
                break
        out.append(part.offset + high)
    return out


def _lower_gamma(shape: float, x: float) -> float:
    """Return the regularised lower incomplete gamma function."""
    if x <= 0:
        return 0.0
    scale = math.exp(-x + shape * math.log(x) - math.lgamma(shape))
    if x < shape + 1:
        term = total = 1 / shape
        n = shape
        for _ in range(500):
            n += 1
            term *= x / n
            total += term
            if term < total * 1e-12:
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
        if abs(step - 1) < 1e-12:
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


def gamma_quantile(mean: float, variance: float, level: float) -> float:
    """Return the ``level`` quantile of a gamma time with this average and variance."""
    if mean <= 0:
        return 0.0
    if variance <= 1e-6 * mean * mean:
        return mean
    shape = min(max(mean * mean / variance, 0.02), 1e6)
    position = 40 * math.log(shape)
    low = math.floor(position)
    share = position - low
    first = _gamma_factor(low, level)
    if share < 1e-9:
        return mean * first
    return mean * (first + share * (_gamma_factor(low + 1, level) - first))


def gamma_share(mean: float, variance: float, limit: float) -> float:
    """Return the share of a gamma time with this average and variance that is within limit."""
    if mean <= 0 or variance <= 0:
        return 1.0 if mean <= limit else 0.0
    return _lower_gamma(mean * mean / variance, limit * mean / variance)


def fitted_percentile(mean: float, variance: float, level: float, offset: float = 0.0) -> float:
    """Return a percentile of a gamma time above ``offset`` with this average and variance."""
    return offset + gamma_quantile(max(mean - offset, 0.0), variance, level)


def slowest(parts: Sequence[Part]) -> Part:
    """Return the time until the slowest of several parts that run side by side is done.

    The averages of the largest value and of its square are integrated from the product of
    the parts' distributions, and a gamma time with that average and variance stands in for
    it.
    """
    if len(parts) == 1:
        return parts[0]
    top = max(p.mean + 12 * math.sqrt(p.variance) for p in parts)
    least = max(p.offset for p in parts)
    if top <= 0 or all(p.variance <= 0 for p in parts):
        return Fixed(max((p.mean for p in parts), default=0.0))
    steps = 160
    width = (top - least) / steps
    if width <= 0:
        return Fixed(top)
    first = second = 0.0
    for i in range(steps):
        t = least + (i + 0.5) * width
        inside = 1.0
        for part in parts:
            inside *= 1.0 - survival(part, t)
        above = 1.0 - inside
        first += above * width
        second += 2 * (t - least) * above * width
    return Sum((Fixed(least), Gamma(first, max(second - first * first, 0.0))))
