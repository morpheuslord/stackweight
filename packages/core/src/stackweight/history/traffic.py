"""How much goes from one part of a system to another, on both sides of a comparison."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from stackweight.history.model import TrafficChange
from stackweight.load.engine import LoadResult

__all__ = ["traffic_between"]

_COUNTED: Final = "ops/s"
"""The unit of operations somebody can count. Bytes and working time are not requests."""
_UNITS: Final[Mapping[str, str]] = {
    "db_read": "reads",
    "cache_read": "reads",
    "object_get": "reads",
    "db_write": "writes",
    "cache_write": "writes",
    "object_put": "writes",
    "queue_message": "messages",
}

type _Pair = tuple[str, str]


def _at_peak(
    load: LoadResult | None, names: Mapping[str, str], units: dict[_Pair, set[str]]
) -> dict[_Pair, float]:
    out: dict[_Pair, float] = {}
    if load is None:
        return out
    for hop in load.routing.hops:
        if hop.unit != _COUNTED or hop.source == hop.target:
            continue
        pair = names.get(hop.source, hop.source), names.get(hop.target, hop.target)
        units.setdefault(pair, set()).add(_UNITS.get(hop.operation, "requests"))
        calm = sum(hop.by_action.get(action, 0.0) for action in load.routing.steady)
        peak = (hop.per_s_avg - calm) * load.routing.peak_factor + calm
        out[pair] = out.get(pair, 0.0) + peak
    return out


def traffic_between(
    before: LoadResult | None, after: LoadResult | None, names: Mapping[str, str] | None = None
) -> list[TrafficChange]:
    """Return the operations a second between each two parts at the peak, the busiest first.

    Args:
        before: The earlier load, or None without a load definition.
        after: The later load.
        names: The later address of each earlier address that has another one now.
    """
    units: dict[_Pair, set[str]] = {}
    old, new = _at_peak(before, names or {}, units), _at_peak(after, {}, units)
    found = [
        TrafficChange(
            source=pair[0],
            target=pair[1],
            unit=next(iter(units[pair])) if len(units[pair]) == 1 else "requests",
            before_per_s=old.get(pair, 0.0) if before is not None else None,
            after_per_s=new.get(pair, 0.0) if after is not None else None,
        )
        for pair in old.keys() | new.keys()
    ]
    return sorted(
        found, key=lambda t: (-max(t.before_per_s or 0, t.after_per_s or 0), t.source, t.target)
    )
