"""Sweeps: utilisation and monthly cost across a series of driver scales (design 10.4).

Points are computed coarse first (:func:`refinement_order`): the two ends, then the middle,
then the points between, so a caller that shows partial results (``on_partial``) has the
shape of the whole curve after a few points.

Routing is linear in the action rates, so the evaluator routes each action once at one event
per second (:class:`LoadBasis`) and adds the actions up at each point instead of routing
every point again.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from stackweight.estimate.model import Flow
from stackweight.load.capacity import Utilisation
from stackweight.load.keys import pair_key
from stackweight.load.routing import RoutingResult
from stackweight.timeline.sizes import Size, Sizes

__all__ = [
    "COARSE_POINTS",
    "LoadBasis",
    "Sweep",
    "SweepPoint",
    "peaks_of",
    "refinement_order",
    "run_sweep",
    "sweep_scales",
]

DEFAULT_POINTS = 20
DEFAULT_LOW = 0.1
DEFAULT_HIGH = 5.0
COARSE_POINTS = 5
"""Points computed before the first partial result is reported."""


class SweepPoint(BaseModel):
    """Results at one driver scale.

    Attributes:
        scale: The driver scale.
        total_usd: The monthly total of the priced line items at that scale; None when cost
            was not computed, or when nothing that costs money is priced.
        util_peak: Peak utilisation per ``"<address>|<dimension>"``, for assessable pairs
            with a finite figure.
        unpriced: Resources without a price at that scale, so ``total_usd`` leaves them out.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    scale: float
    total_usd: Decimal | None
    util_peak: dict[str, float]
    unpriced: int = 0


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


def refinement_order(n: int) -> list[int]:
    """Return the indices ``0 .. n-1`` coarse first: both ends, then halves, then quarters.

    Every prefix is spread across the whole range, so the first few points already show the
    shape of the curve.
    """
    if n <= 0:
        return []
    order = [0] if n == 1 else [0, n - 1]
    seen = set(order)
    segments = [(0, n - 1)]
    while segments:
        following: list[tuple[int, int]] = []
        for lo, hi in segments:
            if hi - lo < 2:
                continue
            mid = (lo + hi) // 2
            if mid not in seen:
                seen.add(mid)
                order.append(mid)
            following += [(lo, mid), (mid, hi)]
        segments = following
    return order


def peaks_of(utils: Sequence[Utilisation]) -> dict[str, float]:
    """Return peak utilisation per pair key, for assessable pairs with a finite figure."""
    return {
        pair_key(u.address, u.dimension): u.util_peak
        for u in utils
        if u.assessable and u.util_peak is not None
    }


@dataclass(frozen=True, slots=True)
class LoadBasis:
    """The load of each action alone at one event per second.

    Routing is linear in the action rates: an action's demand, usage and flows are its rate
    times what one event per second gives, and the load of several actions is the sum of
    theirs. :meth:`at` adds the actions up at any rates, so a sweep routes each action once
    instead of routing every point. Capacities do not depend on demand.

    Attributes:
        peaks: Per action, peak utilisation per pair key, for pairs with a capacity.
        unbounded: Pair keys whose utilisation is not a finite number (no usable capacity).
        usage: Per action, monthly usage per address and usage key.
        flows: Per action, bytes per month per ``(source, target, via, assumed)``.
        scaled: The size of every pair whose instances scaling adds to, by address and pair key.
    """

    peaks: dict[str, dict[str, float]]
    unbounded: frozenset[str]
    usage: dict[str, dict[str, dict[str, float]]]
    flows: dict[str, dict[tuple[str, str, str | None, bool], float]]
    scaled: dict[str, dict[str, Size]] = field(default_factory=dict)

    @staticmethod
    def build(
        per_action: Mapping[
            str, tuple[RoutingResult, Sequence[Utilisation], Mapping[str, Mapping[str, float]]]
        ],
        sizes: Sizes | None = None,
    ) -> LoadBasis:
        """Build the basis from each action's routing, utilisation and usage at one event/s.

        Args:
            per_action: These, with the instances that every group starts with.
            sizes: How many more its scaling can add.
        """
        scaled: dict[str, dict[str, Size]] = {}
        for (address, dimension), size in (sizes or {}).items():
            if size.most > 1:
                scaled.setdefault(address, {})[pair_key(address, dimension)] = size
        peaks: dict[str, dict[str, float]] = {}
        unbounded: set[str] = set()
        usage: dict[str, dict[str, dict[str, float]]] = {}
        flows: dict[str, dict[tuple[str, str, str | None, bool], float]] = {}
        for action, (routed, utils, used) in per_action.items():
            mine: dict[str, float] = {}
            for u in utils:
                if not u.assessable:
                    continue
                key = pair_key(u.address, u.dimension)
                if u.util_peak is None:
                    unbounded.add(key)
                else:
                    mine[key] = u.util_peak
            peaks[action] = mine
            usage[action] = {a: dict(keys) for a, keys in used.items()}
            moved: dict[tuple[str, str, str | None, bool], float] = {}
            for f in routed.flows:
                k = (f.source, f.target, f.via, f.assumed)
                moved[k] = moved.get(k, 0.0) + f.bytes_per_month
            flows[action] = moved
        return LoadBasis(peaks, frozenset(unbounded), usage, flows, scaled)

    def at(
        self, rates: Mapping[str, float]
    ) -> tuple[dict[str, float], dict[str, dict[str, float]], list[Flow]]:
        """Return peak utilisation per pair key, usage and flows at ``rates`` (events/s).

        A pair that is unbounded for an action with a rate above zero is left out, as a full
        routing leaves out a pair whose utilisation is not finite.
        """
        peaks: dict[str, float] = {}
        usage: dict[str, dict[str, float]] = {}
        moved: dict[tuple[str, str, str | None, bool], float] = {}
        for action in sorted(self.peaks):
            rate = rates.get(action, 0.0)
            for key, value in self.peaks[action].items():
                peaks[key] = peaks.get(key, 0.0) + value * rate
            for address, keys in self.usage[action].items():
                into = usage.setdefault(address, {})
                for name, value in keys.items():
                    into[name] = into.get(name, 0.0) + value * rate
            for k, value in self.flows[action].items():
                moved[k] = moved.get(k, 0.0) + value * rate
        for key in self.unbounded:
            peaks.pop(key, None)
        for pairs in self.scaled.values():
            here = {key: size for key, size in pairs.items() if key in peaks}
            grown = max((size.grown(peaks[key]) for key, size in here.items()), default=1.0)
            for key in here:
                peaks[key] /= grown
        flows = [
            Flow(source=s, target=t, via=v, bytes_per_month=b, assumed=a)
            for (s, t, v, a), b in sorted(
                moved.items(), key=lambda i: (i[0][0], i[0][1], i[0][2] or "", i[0][3])
            )
            if b > 0
        ]
        return peaks, usage, flows


type PointResult = (
    tuple[Decimal | None, Mapping[str, float]] | tuple[Decimal | None, Mapping[str, float], int]
)
"""Monthly total, peak utilisation per pair key and, optionally, the unpriced count."""


def run_sweep(
    evaluate: Callable[[float], PointResult],
    scales: Sequence[float],
    on_point: Callable[[int, int], None] | None = None,
    on_partial: Callable[[Sweep], None] | None = None,
) -> Sweep:
    """Evaluate each scale and collect the monthly total and peak utilisation.

    Scales are evaluated in :func:`refinement_order`; the result lists them in the order
    given.

    Args:
        evaluate: Returns the monthly total, the peak utilisation per pair key and,
            optionally, how many resources are unpriced, at a scale.
        scales: The scales, in increasing order.
        on_point: Called with ``(points done, points in all)`` before the first scale and
            after each one, for progress reports.
        on_partial: Called with the points done so far, in scale order, once
            :data:`COARSE_POINTS` are done (when there are more points than that).
    """
    found: dict[int, SweepPoint] = {}
    total = len(scales)
    if on_point is not None:
        on_point(0, total)
    for index in refinement_order(total):
        result = evaluate(scales[index])
        cost, peaks = result[0], result[1]
        unpriced = result[2] if len(result) == 3 else 0
        found[index] = SweepPoint(
            scale=scales[index], total_usd=cost, util_peak=dict(peaks), unpriced=unpriced
        )
        if on_point is not None:
            on_point(len(found), total)
        if on_partial is not None and len(found) == COARSE_POINTS and total > COARSE_POINTS:
            on_partial(Sweep(points=[found[i] for i in sorted(found)]))
    return Sweep(points=[found[i] for i in range(total)])
