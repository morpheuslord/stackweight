"""Discounts a provider applies by itself, with nothing to buy or ask for.

Google Cloud takes a share off machines that run for more than a quarter of the month: 30% for
the N1, M1 and M2 families and 20% for N2, N2D and C2, when they run all of it. The price list
holds the price before that discount, so an estimate that stops at the list is too high.

The catalog holds what each quarter of the month costs, as a percentage of the list price. The
discount is the average over the hours the stack runs: all of the month unless the project's
``month_hours`` says otherwise. Each becomes one negative line on ``adjustment.<provider>``,
equal to its percentage of the prices it matches. The share of them that a commitment covers
gets no automatic discount, as the provider states, and is left out.

A group that a load profile makes larger and smaller has machines that run only part of the
month, and those earn less: a simulation leaves the shares of its machine hours in
:data:`RUNNING_SHARES`.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from itertools import pairwise
from typing import Final

from stackweight.catalog.schema import AutomaticDiscount
from stackweight.estimate.components import PricedComponent
from stackweight.estimate.model import LineItem
from stackweight.models.resource import Resource
from stackweight.pricing.matcher import filters_match
from stackweight.providers import provider_label
from stackweight.units import HOURS_PER_MONTH

__all__ = [
    "AUTOMATIC_DISCOUNT_ID",
    "RUNNING_SHARES",
    "automatic_discounts",
    "full_month_share",
    "running_shares",
]

AUTOMATIC_DISCOUNT_ID: Final = "adjustment:automatic_discount"
RUNNING_SHARES: Final = "running_shares"
"""Set on a group by a simulation: how its machine hours fall into the quarters of the month.

Machines that run all of it give ``[0.25, 0.25, 0.25, 0.25]``. The part of a group that is there
for a tenth of the month has all of its hours in the first quarter."""
SHORTEST_MONTH: Final = 28 * 24
"""Hours of a February: a machine that runs all of it has run the whole month."""
_HUNDRED: Final = Decimal(100)


def automatic_discounts(
    components: Iterable[PricedComponent],
    discounts: Sequence[tuple[str, AutomaticDiscount]],
    covered: Mapping[tuple[str, str], Decimal],
    month_hours: int = HOURS_PER_MONTH,
    resources: Mapping[str, Resource] | None = None,
) -> list[PricedComponent]:
    """Return one line for each discount that takes something off.

    Args:
        components: The priced components, before discounts.
        discounts: The catalog's automatic discounts with their providers.
        covered: The percentage of a component that commitments cover, by address and
            component id.
        month_hours: Hours the stack runs in the month.
        resources: The stack's resources by address, for the groups whose size changes.
    """
    priced = [pc for pc in components if pc.item.priced and pc.tiers]
    out: list[PricedComponent] = []
    for provider, discount in discounts:
        base = saved = Decimal(0)
        off = full_month_share(discount.levels, month_hours)
        for pc in priced:
            if pc.provider == provider and _matches(pc, discount):
                usd = (pc.item.monthly_usd or Decimal(0)) * _open_share(pc, covered)
                base += usd
                shares = _shares_of(pc, resources) if month_hours >= SHORTEST_MONTH else None
                saved += usd * (off if shares is None else _share_off(discount.levels, shares))
        if base > 0 and saved > 0:
            out.append(_line(provider, discount, base, saved))
    return out


def running_shares(counts: Sequence[float], parts: int = 4) -> list[float]:
    """Return how a group's machine hours fall into equal parts of the month.

    Google Cloud adds up machines that do not run at the same time, so what earns the discount
    is how long each size of the group is reached, whichever machines make it up.

    Args:
        counts: The machines of each step of the time that stands for the month.
        parts: The parts the month is cut into.
    """
    largest_first = sorted(counts, reverse=True)
    total, steps = math.fsum(largest_first), len(largest_first)
    if total <= 0:
        return [1 / parts] * parts
    ends = [math.fsum(_first(largest_first, steps * n / parts)) for n in range(parts + 1)]
    return [(b - a) / total for a, b in pairwise(ends)]


def _first(values: Sequence[float], count: float) -> list[float]:
    """Return the first ``count`` values, the last of them in part when it is not whole."""
    whole = int(count)
    out = list(values[:whole])
    if whole < len(values) and count > whole:
        out.append(values[whole] * (count - whole))
    return out


def _shares_of(
    pc: PricedComponent, resources: Mapping[str, Resource] | None
) -> list[Decimal] | None:
    resource = resources.get(pc.item.address) if resources is not None else None
    given = resource.attributes.get(RUNNING_SHARES) if resource is not None else None
    if given is None or not isinstance(given.value, list):
        return None
    return [Decimal(str(share)) for share in given.value]


def _share_off(levels: Sequence[Decimal], shares: Sequence[Decimal]) -> Decimal:
    paid = (level / _HUNDRED * share for level, share in zip(levels, shares, strict=True))
    return 1 - sum(paid, Decimal(0))


def full_month_share(levels: Sequence[Decimal], hours: int) -> Decimal:
    """Return the fraction taken off for running ``hours``, given what each part costs.

    Args:
        levels: The percentage of the price paid in each equal part of the month.
        hours: Hours the stack runs. The hours of the shortest month are a whole month.
    """
    whole = hours >= SHORTEST_MONTH
    parts = Decimal(HOURS_PER_MONTH if whole else hours) / HOURS_PER_MONTH * len(levels)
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
    provider: str, discount: AutomaticDiscount, base: Decimal, saved: Decimal
) -> PricedComponent:
    item = LineItem(
        address=f"adjustment.{provider}",
        component_id=AUTOMATIC_DISCOUNT_ID,
        category="fixed",
        quantity=base,
        unit="USD",
        unit_price_usd=-saved / base,
        monthly_usd=-saved,
        priced=True,
        reason=None,
        rule_id=f"{provider}.automatic.{discount.id}",
        label=f"{provider_label(provider)}: {discount.label}",
    )
    return PricedComponent(item, provider, "adjustment")
