"""Apply a project's discounts, work out the cost range, and convert to the display currency.

- Account-wide tiers and free allowances come first, in :mod:`stackweight.estimate.account`.
- Discounts: one line item ``adjustment:discount`` per provider with a percentage, on
  address ``adjustment.<provider>``, equal to minus that percentage of the provider's priced
  total after commitments. Its quantity is that total in USD and its unit price the negative
  fraction, so quantity times unit price is the line's cost.
- Range: the totals with every usage-driven priced item (one that reads usage figures or
  prices a data flow) recosted at ``range_low`` and ``range_high`` times its quantity. The
  account-wide tiers and free allowances are settled again on the scaled quantities, so
  pooled items cross tiers and allowances cover them as they do at the expected quantities;
  fixed items and commitment lines stay as they are, and discounts are recomputed on the
  scaled totals.
- Display currency: the expected total and range times the manual rate, with the note
  ``converted at <rate> on <date>``. USD figures are never changed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal

from stackweight.estimate.account import (
    ACCOUNT_CREDIT_ID,
    FREE_ALLOWANCE_ID,
    AccountCredit,
    AccountPricing,
    Allowances,
)
from stackweight.estimate.adjustments import DisplayCurrency, PricingAdjustments, multiplier
from stackweight.estimate.components import PricedComponent
from stackweight.estimate.model import DisplayTotal, LineItem

__all__ = ["cost_range", "discount_components", "display_total"]

_HUNDRED = Decimal(100)
DISCOUNT_ID = "adjustment:discount"


def _by_provider(components: Iterable[PricedComponent]) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for pc in components:
        if pc.item.monthly_usd is not None:
            out[pc.provider] = out.get(pc.provider, Decimal(0)) + pc.item.monthly_usd
    return out


def discount_components(
    components: Iterable[PricedComponent], discount_pct: Mapping[str, Decimal]
) -> list[PricedComponent]:
    """Return one discount line per provider with a non-zero percentage and priced items."""
    subtotals = _by_provider(components)
    out: list[PricedComponent] = []
    for provider in sorted(discount_pct):
        pct = discount_pct[provider]
        base = subtotals.get(provider)
        if not pct or base is None:
            continue
        rate = -pct / _HUNDRED
        item = LineItem(
            address=f"adjustment.{provider}",
            component_id=DISCOUNT_ID,
            category="fixed",
            quantity=base,
            unit="USD",
            unit_price_usd=rate,
            monthly_usd=base * rate,
            priced=True,
        )
        out.append(PricedComponent(item, provider, "adjustment"))
    return out


def cost_range(
    components: Iterable[PricedComponent],
    adjustments: PricingAdjustments,
    allowances: Allowances = (),
    plan_credits: Sequence[AccountCredit] = (),
) -> tuple[Decimal, Decimal] | None:
    """Return the monthly totals at the low and high usage multipliers.

    Args:
        components: Every component of the estimate, discount and allowance lines included.
        adjustments: The settings holding the multipliers, discounts and the free allowance
            switch.
        allowances: The catalog's free allowances, with their provider.
        plan_credits: The credits of the plans the stack uses.

    Returns:
        ``(low, high)``, or ``None`` when a scaled quantity runs past a price's last tier.
    """
    recomputed = {DISCOUNT_ID, FREE_ALLOWANCE_ID, ACCOUNT_CREDIT_ID}
    kept = [pc for pc in components if pc.item.component_id not in recomputed]
    account = AccountPricing(kept, allowances, plan_credits)
    ends: list[Decimal] = []
    for factor in (adjustments.range_low, adjustments.range_high):
        scaled = account.provider_totals(multiplier(factor), adjustments.free_allowances)
        if scaled is None:
            return None
        total = sum(scaled.values(), Decimal(0))
        for provider, amount in scaled.items():
            total -= amount * adjustments.discount_pct.get(provider, Decimal(0)) / _HUNDRED
        ends.append(total)
    return ends[0], ends[1]


def display_total(
    total: Decimal, usd_range: tuple[Decimal, Decimal] | None, display: DisplayCurrency
) -> DisplayTotal:
    """Convert the expected total and range to the display currency."""
    rate = display.usd_rate
    low, high = usd_range if usd_range is not None else (total, total)
    return DisplayTotal(
        code=display.code,
        total=total * rate,
        range=(low * rate, high * rate),
        usd_rate=rate,
        rate_date=display.rate_date,
        note=f"converted at {rate} on {display.rate_date.isoformat()}",
    )
