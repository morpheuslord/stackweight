"""How long work takes on a CPU that every request in progress shares.

With processor sharing a request is slowed by whoever is there while it runs. Two things make
its time vary: how much work it brings, and how crowded the CPU is meanwhile. A short request
sees the crowd it arrives in and nothing else; a long one sees the crowd change and pays close
to the average. The time is therefore split by the size of the work (:func:`sizes`), and for
each size the average delay and its variance are known (:func:`delay_variance`):

- the average is proportional to the work, whatever the spread of the work is (Kleinrock, 1967);
- the variance for one server and exponential work is that of Coffman, Muntz and Trotter (1970).
  Written as a crowd whose memory fades, the same expression covers other spreads, with the
  average residual work as its time scale (the limit for long work is Ott's, 1984), and several
  servers, with Erlang's C for the chance of finding them all busy.
"""

from __future__ import annotations

import cmath
import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from stackweight.timeline.distribution import Transform, gamma_quantile, gamma_share

__all__ = ["Shared", "Size", "delay_variance", "sizes"]

_LEVELS: Final = (0.3, 0.6, 0.8, 0.93, 0.985)
"""Where the sizes are split: finer at the top, where high percentiles come from."""


@dataclass(frozen=True, slots=True)
class Size:
    """A class of requests with about the same work, as multiples of the average.

    Attributes:
        share: The part of requests in it.
        mean: Their average work.
        variance: The variance of their work.
    """

    share: float
    mean: float
    variance: float


@lru_cache(maxsize=512)
def _sizes(step: int) -> tuple[Size, ...]:
    spread = step / 100
    if spread <= 0:
        return (Size(1.0, 1.0, 0.0),)
    # The work is gamma distributed. What the requests under a limit bring is again a gamma
    # distribution, with one more to its shape.
    limits = [gamma_quantile(1.0, spread, level) for level in _LEVELS]
    once = [gamma_share(1 + spread, spread * (1 + spread), q) for q in limits]
    twice = [gamma_share(1 + 2 * spread, spread * (1 + 2 * spread), q) for q in limits]
    square = 1 + spread
    out: list[Size] = []
    before = (0.0, 0.0, 0.0)
    counts = [gamma_share(1.0, spread, q) for q in limits]
    for here in [*zip(counts, once, twice, strict=True), (1.0, 1.0, 1.0)]:
        share, first, second = (a - b for a, b in zip(here, before, strict=True))
        before = here
        if share > 0:
            mean = first / share
            out.append(Size(share, mean, max(square * second / share - mean * mean, 0.0)))
    return tuple(out)


def sizes(spread: float) -> tuple[Size, ...]:
    """Split work with this squared coefficient of variation into classes of size."""
    return _sizes(round(min(spread, 100.0) * 100))


def delay_variance(
    work: float, stretch: float, chance: float, servers: int, residual: float,
    certain: float = 0.0,
) -> float:  # fmt: skip
    """Return the variance of the delay of one piece of work on a shared CPU.

    Args:
        work: The time it needs with a server to itself.
        stretch: The average delay, as a multiple of the work.
        chance: The chance of finding every server busy.
        servers: Servers that share the work.
        residual: The average work still to do of a request found in service.
        certain: The part of ``stretch`` that is the same for everyone.
    """
    chances = stretch - certain
    if chances <= 1e-9 * stretch or work <= 0 or chance <= 0:
        return 0.0
    # The crowd an arrival finds: none, or a geometric number beyond the servers.
    found = chances * chances * (1 + max(0.0, _spare(chance, servers)) - chance) / chance
    fades = work * (1 + stretch) * chance * chance / (servers * chances * chances)
    u = fades / max(residual, 1e-12)
    kept = 1 - u / 3 if u < 1e-3 else 2 * (math.exp(-u) - 1 + u) / (u * u)
    return work * work * found * kept


@lru_cache(maxsize=4096)
def _spare(chance: float, servers: int) -> float:
    """Return the utilisation at which ``servers`` are all busy with this chance, roughly."""
    return float(chance ** (1 / (math.sqrt(2 * (servers + 1)) - 1)))


@dataclass(frozen=True, slots=True)
class Shared:
    """The time of work on a shared CPU, by size of the work.

    Attributes:
        classes: Share, average and variance of each class.
    """

    classes: tuple[tuple[float, float, float], ...]

    @staticmethod
    def of(
        base: float,
        own: float,
        spread: float,
        stretch: float,
        chance: float,
        servers: int,
        residual: float,
        certain: float = 0.0,
    ) -> Shared:
        """Work out the classes.

        Args:
            base: The average time when nothing else is running.
            own: The part of it that needs the CPU.
            spread: The squared coefficient of variation of the work.
            stretch: The average delay, as a multiple of the work.
            chance: The chance of finding every server busy.
            servers: Servers that share the work.
            residual: The average work still to do of a request found in service.
            certain: The part of ``stretch`` that is the same for everyone.
        """
        whole = base + own * stretch
        return Shared(
            tuple(
                (
                    size.share,
                    whole * size.mean,
                    whole * whole * size.variance
                    + delay_variance(own * size.mean, stretch, chance, servers, residual, certain),
                )
                for size in sizes(spread)
            )
        )

    @property
    def mean(self) -> float:
        """The average."""
        return sum(share * mean for share, mean, _ in self.classes)

    @property
    def variance(self) -> float:
        """The variance."""
        square = sum(share * (var + mean * mean) for share, mean, var in self.classes)
        return square - self.mean**2

    @property
    def offset(self) -> float:
        """Zero."""
        return 0.0

    def transform(self) -> Transform | None:
        """Return the transform of the mixture of gamma times, one per class."""
        terms = [
            (share, var / mean, -mean * mean / var)
            if var > 1e-9 * mean * mean
            else (share, 0, mean)
            for share, mean, var in self.classes
            if mean > 0
        ]
        at_once = math.fsum(share for share, mean, _ in self.classes if mean <= 0)
        exp, log = cmath.exp, cmath.log

        def mixture(s: complex) -> complex:
            total = complex(at_once)
            for share, scale, power in terms:
                total += share * (exp(power * log(1 + s * scale)) if scale else exp(-s * power))
            return total

        return mixture
