"""Apply a project's discounts, work out the cost range, and convert to the display currency.

- Account-wide tiers and free allowances come first, in :mod:`stackweight.estimate.account`.
- Discounts: one line item ``adjustment:discount`` per provider with a percentage, on
  address ``adjustment.<provider>``, equal to minus that percentage of the provider's priced
  total after commitments. Its quantity is that total in USD and its unit price the negative
  fraction, so quantity times unit price is the line's cost.
- Credits: one line item ``adjustment:credit`` per provider with a credit this month, up to
  what is left of its bill after the discounts.
- Range: the totals with every usage-driven priced item (one that reads usage figures or
  prices a data flow) recosted at ``range_low`` and ``range_high`` times its quantity. The
  account-wide tiers and free allowances are settled again on the scaled quantities, so
  pooled items cross tiers and allowances cover them as they do at the expected quantities;
  fixed items and commitment lines stay as they are, and discounts are recomputed on the
  scaled totals. Items that rest on usage figures nobody gave are left out of this and add
  what they cost at the lowest and highest of those figures.
- Display currency: the expected total and range times the manual rate, with the note
  ``converted at <rate> on <date>``. USD figures are never changed.
"""

from __future__ import annotations

from collections.abc import Container, Iterable, Mapping, Sequence
from decimal import Decimal

from stackweight.estimate.account import (
    ACCOUNT_CREDIT_ID,
    FREE_ALLOWANCE_ID,
    AccountCredit,
    AccountPricing,
    Allowances,
)
from stackweight.estimate.adjustments import DisplayCurrency, PricingAdjustments, multiplier
from stackweight.estimate.components import PricedComponent, with_item
from stackweight.estimate.model import DisplayTotal, LineItem, WorkedOutTotal
from stackweight.pricing.errors import TierError
from stackweight.pricing.matcher import tiered_cost
from stackweight.providers import provider_label

__all__ = [
    "cost_range",
    "credit_components",
    "discount_components",
    "display_total",
    "total_without",
]

_HUNDRED = Decimal(100)
DISCOUNT_ID = "adjustment:discount"
CREDIT_ID = "adjustment:credit"


def _by_provider(components: Iterable[PricedComponent]) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for pc in components:
        if pc.item.monthly_usd is not None:
            out[pc.provider] = out.get(pc.provider, Decimal(0)) + pc.item.monthly_usd
    return out


def discount_components(
    components: Iterable[PricedComponent], discount_pct: Mapping[str, Decimal]
) -> list[PricedComponent]:
    """Return one discount line per provider with a non-zero percentage and priced items.

    A price a person entered is what they pay, so nothing more comes off it.
    """
    subtotals = _by_provider(pc for pc in components if pc.item.own_price is None)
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


def credit_components(
    components: Iterable[PricedComponent], credits_usd: Mapping[str, Decimal]
) -> list[PricedComponent]:
    """Return one line per provider whose bill a credit of the account pays for, or part of it."""
    subtotals = _by_provider(components)
    out: list[PricedComponent] = []
    for provider in sorted(credits_usd):
        paid = min(credits_usd[provider], subtotals.get(provider, Decimal(0)))
        if paid <= 0:
            continue
        item = LineItem(
            address=f"adjustment.{provider}",
            component_id=CREDIT_ID,
            category="fixed",
            quantity=paid,
            unit="USD",
            unit_price_usd=Decimal(-1),
            monthly_usd=-paid,
            priced=True,
            label=f"{provider_label(provider)} credit",
        )
        out.append(PricedComponent(item, provider, "adjustment"))
    return out


def cost_range(
    components: Iterable[PricedComponent],
    adjustments: PricingAdjustments,
    allowances: Allowances = (),
    plan_credits: Sequence[AccountCredit] = (),
    worked_out: WorkedOutTotal | None = None,
) -> tuple[Decimal, Decimal] | None:
    """Return the monthly totals at the low and high usage multipliers.

    A line that rests on worked-out figures has its own range, so the multipliers leave it
    alone and ``worked_out`` is added at its lowest and highest.

    Args:
        components: Every component of the estimate, discount and allowance lines included.
        adjustments: The settings holding the multipliers, discounts and the free allowance
            switch.
        allowances: The catalog's free allowances, with their provider.
        plan_credits: The credits of the plans the stack uses.
        worked_out: What the lines on worked-out figures add to the total.

    Returns:
        ``(low, high)``, or ``None`` when a scaled quantity runs past a price's last tier.
    """
    if worked_out is None:
        account = _unsettled(components, allowances, plan_credits)
    else:
        try:
            kept = [_alone(pc) for pc in components if pc.item.worked_out is None]
        except TierError:
            return None
        account = _unsettled(kept, allowances, plan_credits)
    low = _total_at(account, multiplier(adjustments.range_low), adjustments)
    high = _total_at(account, multiplier(adjustments.range_high), adjustments)
    if low is None or high is None:
        return None
    if worked_out is None:
        return low, high
    return low + worked_out.low_usd, high + worked_out.high_usd


def total_without(
    left_out: Container[int],
    components: Sequence[PricedComponent],
    adjustments: PricingAdjustments,
    allowances: Allowances = (),
    plan_credits: Sequence[AccountCredit] = (),
) -> Decimal | None:
    """Return the monthly total without the components at the indexes in ``left_out``."""
    try:
        kept = [_alone(pc) for index, pc in enumerate(components) if index not in left_out]
    except TierError:
        return None
    account = _unsettled(kept, allowances, plan_credits)
    return _total_at(account, Decimal(1), adjustments)


def _alone(priced: PricedComponent) -> PricedComponent:
    """Return a line item that shares volume tiers with others at what it costs by itself."""
    item = priced.item
    if item.tier_pool is None or item.quantity is None:
        return priced
    return with_item(priced, {"monthly_usd": tiered_cost(item.quantity, priced.tiers)})


def _unsettled(
    components: Iterable[PricedComponent],
    allowances: Allowances,
    plan_credits: Sequence[AccountCredit],
) -> AccountPricing:
    """Return what the account pays for, before allowances, credits and discounts."""
    recomputed = {DISCOUNT_ID, CREDIT_ID, FREE_ALLOWANCE_ID, ACCOUNT_CREDIT_ID}
    kept = [pc for pc in components if pc.item.component_id not in recomputed]
    return AccountPricing(kept, allowances, plan_credits)


def _total_at(
    account: AccountPricing, factor: Decimal, adjustments: PricingAdjustments
) -> Decimal | None:
    scaled = account.provider_totals(factor, adjustments.free_allowances)
    if scaled is None:
        return None
    total = sum(scaled.values(), Decimal(0))
    for provider, amount in scaled.items():
        off = amount * adjustments.discount_pct.get(provider, Decimal(0)) / _HUNDRED
        left = max(amount - off, Decimal(0))
        total -= off + min(adjustments.credits_usd.get(provider, Decimal(0)), left)
    return total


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
