"""Sweeps: utilisation and monthly cost across a series of driver scales (design 10.4)."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from stackweight.load.capacity import Utilisation
from stackweight.load.keys import pair_key

__all__ = ["Sweep", "SweepPoint", "run_sweep", "sweep_scales"]

DEFAULT_POINTS = 20
DEFAULT_LOW = 0.1
DEFAULT_HIGH = 5.0


class SweepPoint(BaseModel):
    """Results at one driver scale.

    Attributes:
        scale: The driver scale.
        total_usd: The monthly total at that scale; None when cost was not computed.
        util_peak: Peak utilisation per ``"<address>|<dimension>"``, for assessable pairs
            with a finite figure.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    scale: float
    total_usd: Decimal | None
    util_peak: dict[str, float]


class Sweep(BaseModel):
    """Points in increasing scale order."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    points: list[SweepPoint]


def sweep_scales(
    n: int = DEFAULT_POINTS, low: float = DEFAULT_LOW, high: float = DEFAULT_HIGH
) -> list[float]:
    """Return ``n`` geometrically spaced scales from ``low`` to ``high`` inclusive.

    Raises:
        ValueError: When ``n`` is below 2 or the bounds are not ``0 < low < high``.
    """
    if n < 2 or not 0 < low < high or not math.isfinite(high):
        msg = "a sweep needs at least 2 points and 0 < low < high"
        raise ValueError(msg)
    ratio = (high / low) ** (1 / (n - 1))
    scales = [low * ratio**i for i in range(n)]
    scales[-1] = high
    return scales


def run_sweep(
    evaluate: Callable[[float], tuple[Decimal | None, Sequence[Utilisation]]],
    scales: Sequence[float],
    on_point: Callable[[int, int], None] | None = None,
) -> Sweep:
    """Evaluate each scale and collect the monthly total and peak utilisation.

    ``on_point`` is called with ``(points done, points in all)`` before the first scale and
    after each one, for progress reports.
    """
    points: list[SweepPoint] = []
    if on_point is not None:
        on_point(0, len(scales))
    for scale in scales:
        total, utils = evaluate(scale)
        peaks = {
            pair_key(u.address, u.dimension): u.util_peak
            for u in utils
            if u.assessable and u.util_peak is not None
        }
        points.append(SweepPoint(scale=scale, total_usd=total, util_peak=peaks))
        if on_point is not None:
            on_point(len(points), len(scales))
    return Sweep(points=points)
