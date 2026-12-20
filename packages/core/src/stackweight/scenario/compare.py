"""Comparing two evaluations: cost and utilisation deltas (design section 11)."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from stackweight.scenario.evaluator import Evaluation, cost_by_address

__all__ = ["Comparison", "LineItemDelta", "ResourceDelta", "compare"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class ResourceDelta(_Model):
    """One resource before and after.

    Attributes:
        address: The resource address.
        before_usd: Monthly cost in the base evaluation (zero when absent or unpriced).
        after_usd: Monthly cost in the other evaluation.
        before_util_peak: The highest finite peak utilisation in the base, if any.
        after_util_peak: The same in the other evaluation.
    """

    address: str
    before_usd: Decimal
    after_usd: Decimal
    before_util_peak: float | None
    after_util_peak: float | None


class LineItemDelta(_Model):
    """One line item before and after, keyed by address, component and category."""

    address: str
    component_id: str
    category: str
    before_usd: Decimal | None
    after_usd: Decimal | None


class Comparison(_Model):
    """The difference from a base evaluation to another.

    Attributes:
        total_delta_usd: Other total minus base total.
        resource_deltas: Resources whose cost or peak utilisation changed, by address.
        line_item_deltas: Line items whose cost changed, appeared or went away.
    """

    total_delta_usd: Decimal
    resource_deltas: list[ResourceDelta]
    line_item_deltas: list[LineItemDelta]


def _peaks(evaluation: Evaluation) -> dict[str, float]:
    out: dict[str, float] = {}
    if evaluation.load is None:
        return out
    for u in evaluation.load.utilisation:
        if u.util_peak is not None:
            out[u.address] = max(out.get(u.address, 0.0), u.util_peak)
    return out


def _items(evaluation: Evaluation) -> dict[tuple[str, str, str], Decimal | None]:
    out: dict[tuple[str, str, str], Decimal | None] = {}
    for item in evaluation.estimate.line_items:
        key = (item.address, item.component_id, item.category)
        if item.flow is not None:
            flow = item.flow
            key = (item.address, f"{item.component_id}:{flow.source}>{flow.target}", item.category)
        previous = out.get(key)
        if item.monthly_usd is None:
            out.setdefault(key, None)
        else:
            out[key] = item.monthly_usd + (previous or Decimal(0))
    return out


def compare(base: Evaluation, other: Evaluation) -> Comparison:
    """Return the cost and utilisation deltas from ``base`` to ``other``."""
    costs = (cost_by_address(base.estimate.line_items), cost_by_address(other.estimate.line_items))
    peaks = (_peaks(base), _peaks(other))
    addresses = sorted(set(costs[0]) | set(costs[1]) | set(peaks[0]) | set(peaks[1]))
    resources: list[ResourceDelta] = []
    zero = Decimal(0)
    for address in addresses:
        before, after = costs[0].get(address, zero), costs[1].get(address, zero)
        util_before, util_after = peaks[0].get(address), peaks[1].get(address)
        if before == after and util_before == util_after:
            continue
        resources.append(
            ResourceDelta(
                address=address,
                before_usd=before,
                after_usd=after,
                before_util_peak=util_before,
                after_util_peak=util_after,
            )
        )
    items = (_items(base), _items(other))
    line_items = [
        LineItemDelta(
            address=key[0],
            component_id=key[1],
            category=key[2],
            before_usd=items[0].get(key),
            after_usd=items[1].get(key),
        )
        for key in sorted(set(items[0]) | set(items[1]))
        if key not in items[0] or key not in items[1] or items[0][key] != items[1][key]
    ]
    return Comparison(
        total_delta_usd=other.estimate.totals.total_usd - base.estimate.totals.total_usd,
        resource_deltas=resources,
        line_item_deltas=line_items,
    )
