"""A bill worked out by hand, and the check that an estimate has exactly its lines.

A :class:`Stack` lists every charge it should have as arithmetic on published prices.
:func:`assert_bill` fails on a missing line, an extra one or half a cent of difference.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Final

from stackweight.estimate.derived import UsageContext
from stackweight.estimate.model import Estimate, Flow
from support.realism import estimate

GIB: Final = 1024**3
HOURS: Final = 730
MILLION: Final = 1_000_000
AWS_FREE: Final = ("adjustment.aws", "adjustment:free_allowance")
AZURE_FREE: Final = ("adjustment.azure", "adjustment:free_allowance")
GCP_FREE: Final = ("adjustment.gcp", "adjustment:free_allowance")


def usd(price: str) -> Decimal:
    """Return a price as written on a page."""
    return Decimal(price)


@dataclass(frozen=True)
class Stack:
    """A stack, its usage and the bill worked out by hand.

    Attributes:
        name: The test id.
        resources: Attributes by address.
        usage: Usage figures by address.
        bill: Dollars by address and component id, as arithmetic on published prices.
        flows: Data moving between resources or to the internet.
        context: The month of the stack's life and the shape of its day.
        settings: Pricing settings, such as free allowances off.
    """

    name: str
    resources: dict[str, dict[str, Any]]
    usage: dict[str, dict[str, float]]
    bill: dict[tuple[str, str], Decimal]
    flows: Sequence[Flow] = ()
    context: UsageContext = field(default_factory=UsageContext)
    settings: dict[str, Any] = field(default_factory=dict)


def assert_bill(stack: Stack) -> Estimate:
    """Estimate ``stack`` and compare every line with its bill."""
    est = estimate(
        stack.resources,
        stack.usage,
        flows=stack.flows,
        context=stack.context,
        **stack.settings,
    )
    unpriced = [f"{i.address} {i.component_id}: {i.reason}" for i in est.line_items if not i.priced]
    assert not unpriced
    charged: dict[tuple[str, str], Decimal] = {}
    for item in est.line_items:
        if item.monthly_usd:
            key = (item.address, item.component_id)
            charged[key] = charged.get(key, Decimal(0)) + item.monthly_usd
    by_hand = {key: cost for key, cost in stack.bill.items() if cost}
    assert charged.keys() == by_hand.keys()
    half_a_cent = Decimal("0.005")
    apart = {
        k: (charged[k], by_hand[k]) for k in by_hand if abs(charged[k] - by_hand[k]) > half_a_cent
    }
    assert not apart
    assert abs(est.totals.total_usd - sum(by_hand.values())) < Decimal("0.01")
    return est
