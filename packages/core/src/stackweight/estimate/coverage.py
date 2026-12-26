"""Coverage counts and score, and totals over line items."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from typing import Final

from stackweight.estimate.components import PricedComponent
from stackweight.estimate.model import Coverage, LineItem, ResourceState, Totals
from stackweight.models.left_out import LeftOut

__all__ = ["compute_coverage", "compute_totals", "reason_code"]


def reason_code(reason: str) -> str:
    """Return the :class:`UnpricedReason` value a reason starts with."""
    return reason.split(":", 1)[0].strip()


_COVERED: Final = frozenset(
    {ResourceState.PRICED, ResourceState.PRICED_WITH_ASSUMPTIONS, ResourceState.FREE}
)


def compute_coverage(
    states: Mapping[str, ResourceState],
    reasons: Mapping[str, str],
    items: Iterable[LineItem] = (),
    left_out: Sequence[LeftOut] = (),
) -> Coverage:
    """Count resources per state and compute the coverage score.

    The score is ``(priced + priced_with_assumptions + free) / (total - excluded)``, and 1.0
    when nothing is left after exclusions. A priced resource whose traffic or addresses have no
    price counts for the share of its charges that have one, so a total that leaves something
    out never reads as complete.

    Args:
        states: State per resource address.
        reasons: Reason per resource address; unpriced reasons are counted by their code.
        items: The line items, for the charges without a price.
        left_out: What the code asks for that is no resource; nothing of it is covered.
    """
    charges: dict[str, list[int]] = {}
    for item in items:
        if states.get(item.address) in _COVERED:
            seen = charges.setdefault(item.address, [0, 0])
            seen[0] += 1
            seen[1] += not item.priced
    counts = dict.fromkeys(ResourceState, 0)
    unpriced: dict[str, int] = {}
    for address, state in states.items():
        counts[state] += 1
        if state is ResourceState.UNPRICED:
            code = reason_code(reasons.get(address, "unknown"))
            unpriced[code] = unpriced.get(code, 0) + 1
    covered = sum(counts[state] for state in _COVERED)
    missing = [(total, without) for total, without in charges.values() if without]
    considered = len(states) - counts[ResourceState.EXCLUDED] + sum(x.count for x in left_out)
    lost = sum(without / total for total, without in missing)
    return Coverage(
        counts=counts,
        unpriced_reasons=dict(sorted(unpriced.items())),
        score=(covered - lost) / considered if considered else 1.0,
        partly_priced=len(missing),
        charges_without_price=sum(without for _, without in missing),
        left_out=list(left_out),
    )


def compute_totals(components: Iterable[PricedComponent]) -> Totals:
    """Sum priced line items in total and by provider, category and service."""
    total = Decimal(0)
    by_provider: dict[str, Decimal] = {}
    by_category: dict[str, Decimal] = {}
    by_service: dict[str, Decimal] = {}
    for pc in components:
        amount = pc.item.monthly_usd
        if amount is None:
            continue
        total += amount
        for bucket, key in (
            (by_provider, pc.provider),
            (by_category, pc.item.category),
            (by_service, pc.service),
        ):
            bucket[key] = bucket.get(key, Decimal(0)) + amount
    return Totals(
        total_usd=total,
        by_provider=dict(sorted(by_provider.items())),
        by_category=dict(sorted(by_category.items())),
        by_service=dict(sorted(by_service.items())),
    )
