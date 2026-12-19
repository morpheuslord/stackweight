"""Coverage counts and score, and totals over line items."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal

from stackweight.estimate.components import PricedComponent
from stackweight.estimate.model import Coverage, ResourceState, Totals

__all__ = ["compute_coverage", "compute_totals", "reason_code"]


def reason_code(reason: str) -> str:
    """Return the :class:`UnpricedReason` value a reason starts with."""
    return reason.split(":", 1)[0].strip()


def compute_coverage(states: Mapping[str, ResourceState], reasons: Mapping[str, str]) -> Coverage:
    """Count resources per state and compute the coverage score.

    The score is ``(priced + priced_with_assumptions + free) / (total - excluded)``, and 1.0
    when nothing is left after exclusions.

    Args:
        states: State per resource address.
        reasons: Reason per resource address; unpriced reasons are counted by their code.
    """
    counts = dict.fromkeys(ResourceState, 0)
    unpriced: dict[str, int] = {}
    for address, state in states.items():
        counts[state] += 1
        if state is ResourceState.UNPRICED:
            code = reason_code(reasons.get(address, "unknown"))
            unpriced[code] = unpriced.get(code, 0) + 1
    covered = (
        counts[ResourceState.PRICED]
        + counts[ResourceState.PRICED_WITH_ASSUMPTIONS]
        + counts[ResourceState.FREE]
    )
    considered = len(states) - counts[ResourceState.EXCLUDED]
    score = covered / considered if considered else 1.0
    return Coverage(counts=counts, unpriced_reasons=dict(sorted(unpriced.items())), score=score)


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
