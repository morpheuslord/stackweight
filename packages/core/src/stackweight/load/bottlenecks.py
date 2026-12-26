"""Bottleneck ranking and saturation points (design section 10.4).

Bottlenecks are the assessable ``(address, dimension)`` pairs ranked by how much of what they can
do is used at peak, highest first: the one that is full first when everything grows alike. That is
the utilisation, but for a group that scales it counts the instances it may still add.
Unbounded utilisation ranks above every finite figure. Ties go by address and dimension so the
order is deterministic.

The saturation scale of a pair is the driver scale at which its peak utilisation reaches 1.0.
A pair whose demand doubles exactly when the scale doubles is linear, and its scale is
``1 / util_peak``. For any other pair, and for the nodes of a Kubernetes cluster, which grow
with the load, the scale is found by bisection over a function that
re-evaluates the load at a given scale. Pairs that stay under 1.0 up to ``max_scale`` get no
saturation scale.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from stackweight.kubernetes.limits import GROWS_WITH_LOAD
from stackweight.load.capacity import Utilisation

__all__ = [
    "Bottleneck",
    "SaturationMethod",
    "rank_bottlenecks",
    "saturation_scales",
    "with_saturation",
]

type SaturationMethod = Literal["linear", "bisection"]
type _Pair = tuple[str, str]
type Evaluate = Callable[[float], Sequence[Utilisation]]

_MAX_STEPS = 60


class Bottleneck(BaseModel):
    """One assessable pair in bottleneck order.

    Attributes:
        address: The resource address.
        dimension: The capacity dimension.
        util_peak: Utilisation at peak; None when unbounded.
        rank: 1 for the one that is full first.
        saturation_scale: The driver scale at which peak utilisation reaches 1.0.
        saturation_method: How the scale was found.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    address: str
    dimension: str
    util_peak: float | None
    rank: int = Field(ge=1)
    saturation_scale: float | None = None
    saturation_method: SaturationMethod | None = None


def rank_bottlenecks(
    utils: Sequence[Utilisation], left: Mapping[_Pair, float] | None = None
) -> list[Bottleneck]:
    """Rank the assessable pairs by the share of what they can do that the peak uses.

    Args:
        utils: The pairs.
        left: How many times more than at the peak those can do whose scaling may add instances.
    """
    more = left or {}

    def order(u: Utilisation) -> tuple[bool, float, str, str]:
        peak = u.util_peak
        used = (peak or 0.0) / more.get((u.address, u.dimension), 1.0)
        return (peak is not None, -used, u.address, u.dimension)

    ranked = sorted((u for u in utils if u.assessable), key=order)
    return [
        Bottleneck(address=u.address, dimension=u.dimension, util_peak=u.util_peak, rank=i)
        for i, u in enumerate(ranked, start=1)
    ]


def with_saturation(
    bottlenecks: Sequence[Bottleneck], scales: dict[_Pair, tuple[float, str]]
) -> list[Bottleneck]:
    """Return ``bottlenecks`` with their saturation scales filled in."""
    out: list[Bottleneck] = []
    for b in bottlenecks:
        found = scales.get((b.address, b.dimension))
        if found is None:
            out.append(b)
            continue
        scale, method = found
        method_value: SaturationMethod = "linear" if method == "linear" else "bisection"
        out.append(
            b.model_copy(update={"saturation_scale": scale, "saturation_method": method_value})
        )
    return out


class _Cached:
    """Evaluates the load at a scale once per scale and indexes peak utilisation by pair."""

    def __init__(self, evaluate: Evaluate) -> None:
        self._evaluate = evaluate
        self._seen: dict[float, dict[_Pair, Utilisation]] = {}

    def at(self, scale: float) -> dict[_Pair, Utilisation]:
        found = self._seen.get(scale)
        if found is None:
            found = {(u.address, u.dimension): u for u in self._evaluate(scale)}
            self._seen[scale] = found
        return found

    def peak(self, scale: float, pair: _Pair) -> float | None:
        """Return the peak utilisation, ``inf`` when unbounded, None when not assessable."""
        u = self.at(scale).get(pair)
        if u is None or not u.assessable:
            return 0.0 if u is None else None
        return float("inf") if u.util_peak is None else u.util_peak


def _is_linear(one: Utilisation, two: Utilisation | None, tolerance: float) -> bool:
    if two is None:
        return False
    d1, d2 = one.demand.per_s_peak, two.demand.per_s_peak
    return abs(d2 - 2 * d1) <= tolerance * max(2 * d1, 1e-12)


def _grows(u: Utilisation) -> bool:
    """Whether the capacity follows the load, as a cluster's nodes do."""
    return u.capacity is not None and u.capacity.entry_id in GROWS_WITH_LOAD


def _bisect(cached: _Cached, pair: _Pair, max_scale: float, tolerance: float) -> float | None:
    lo, hi = 0.0, 1.0
    while True:
        peak = cached.peak(hi, pair)
        if peak is None:
            return None
        if peak >= 1.0:
            break
        if hi >= max_scale:
            return None
        lo, hi = hi, min(hi * 2, max_scale)
    for _ in range(_MAX_STEPS):
        if hi - lo <= tolerance * hi:
            break
        mid = (lo + hi) / 2
        peak = cached.peak(mid, pair)
        if peak is not None and peak >= 1.0:
            hi = mid
        else:
            lo = mid
    return hi


def saturation_scales(
    evaluate_at_scale: Evaluate,
    current: Sequence[Utilisation],
    max_scale: float = 1000.0,
    tolerance: float = 0.001,
    on_pair: Callable[[int, int], None] | None = None,
) -> dict[_Pair, tuple[float, str]]:
    """Find the driver scale at which each assessable pair reaches full utilisation.

    Args:
        evaluate_at_scale: Re-evaluates utilisation with every count driver multiplied by
            the given scale (relative to the current inputs).
        current: Utilisation at scale 1.
        max_scale: The largest scale searched.
        tolerance: Relative tolerance for the linearity test and the bisection.
        on_pair: Called with ``(pairs done, pairs in all)`` before the first assessable pair
            and after each one, for progress reports.

    Returns:
        ``(scale, "linear" | "bisection")`` per pair that saturates within ``max_scale``.
    """
    cached = _Cached(evaluate_at_scale)
    out: dict[_Pair, tuple[float, str]] = {}
    checked = [u for u in current if u.assessable and u.util_peak is not None and u.util_peak > 0]
    if on_pair is not None:
        on_pair(0, len(checked))
    for done, u in enumerate(checked, start=1):
        pair = (u.address, u.dimension)
        peak = u.util_peak or 0.0
        if not _grows(u) and _is_linear(u, cached.at(2.0).get(pair), tolerance):
            if 1.0 / peak <= max_scale:
                out[pair] = (1.0 / peak, "linear")
        else:
            found = _bisect(cached, pair, max_scale, tolerance)
            if found is not None:
                out[pair] = (found, "bisection")
        if on_pair is not None:
            on_pair(done, len(checked))
    return out
