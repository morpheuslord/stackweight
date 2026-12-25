"""Discounts a provider applies by itself, with nothing to buy or ask for.

Google Cloud takes a share off machines that run for more than a quarter of the month: 30% for
the N1, M1 and M2 families and 20% for N2, N2D and C2, when they run all of it. The price list
holds the price before that discount, so an estimate that stops at the list is too high.

The catalog holds what each quarter of the month costs, as a percentage of the list price. The
discount is the average over the hours the stack runs: all of the month unless the project's
``month_hours`` says otherwise. Each becomes one negative line on ``adjustment.<provider>``,
equal to its percentage of the prices it matches. The share of them that a commitment covers
gets no automatic discount, as the provider states, and is left out.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from typing import Final

from stackweight.catalog.schema import AutomaticDiscount
from stackweight.estimate.components import PricedComponent
from stackweight.estimate.model import LineItem
from stackweight.pricing.matcher import filters_match
from stackweight.providers import provider_label
from stackweight.units import HOURS_PER_MONTH

__all__ = ["AUTOMATIC_DISCOUNT_ID", "automatic_discounts", "full_month_share"]

AUTOMATIC_DISCOUNT_ID: Final = "adjustment:automatic_discount"
_HUNDRED: Final = Decimal(100)


def automatic_discounts(
    components: Iterable[PricedComponent],
    discounts: Sequence[tuple[str, AutomaticDiscount]],
    covered: Mapping[tuple[str, str], Decimal],
    month_hours: int = HOURS_PER_MONTH,
) -> list[PricedComponent]:
    """Return one line for each discount that takes something off.

    Args:
        components: The priced components, before discounts.
        discounts: The catalog's automatic discounts with their providers.
        covered: The percentage of a component that commitments cover, by address and
            component id.
        month_hours: Hours the stack runs in the month.
    """
    priced = [pc for pc in components if pc.item.priced and pc.tiers]
    out: list[PricedComponent] = []
    for provider, discount in discounts:
        base = sum(
            (
                (pc.item.monthly_usd or Decimal(0)) * _open_share(pc, covered)
                for pc in priced
                if pc.provider == provider and _matches(pc, discount)
            ),
            Decimal(0),
        )
        off = full_month_share(discount.levels, month_hours)
        if base > 0 and off > 0:
            out.append(_line(provider, discount, base, off))
    return out


def full_month_share(levels: Sequence[Decimal], hours: int) -> Decimal:
    """Return the fraction taken off for running ``hours``, given what each part costs.

    Args:
        levels: The percentage of the price paid in each equal part of the month.
        hours: Hours the stack runs; a full month's levels apply from 730 on.
    """
    parts = Decimal(min(hours, HOURS_PER_MONTH)) / HOURS_PER_MONTH * len(levels)
    paid = Decimal(0)
    for number, level in enumerate(levels):
        paid += level / _HUNDRED * min(max(parts - number, Decimal(0)), Decimal(1))
    return 1 - paid / parts


def _open_share(pc: PricedComponent, covered: Mapping[tuple[str, str], Decimal]) -> Decimal:
    taken = covered.get((pc.item.address, pc.item.component_id), Decimal(0))
    return (_HUNDRED - taken) / _HUNDRED


def _matches(pc: PricedComponent, discount: AutomaticDiscount) -> bool:
    attributes = pc.tiers[0].attributes
    return any(
        pc.service == price.service and filters_match(attributes, price.filters)
        for price in discount.prices
    )


def _line(
    provider: str, discount: AutomaticDiscount, base: Decimal, off: Decimal
) -> PricedComponent:
    rate = -off
    item = LineItem(
        address=f"adjustment.{provider}",
        component_id=AUTOMATIC_DISCOUNT_ID,
        category="fixed",
        quantity=base,
        unit="USD",
        unit_price_usd=rate,
        monthly_usd=base * rate,
        priced=True,
        reason=None,
        rule_id=f"{provider}.automatic.{discount.id}",
        label=f"{provider_label(provider)}: {discount.label}",
    )
    return PricedComponent(item, provider, "adjustment")
