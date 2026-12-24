"""Plan fees and credits a provider charges once for the whole account.

Hosting and data platforms sell their services on a plan: Cloudflare's Workers Paid plan,
Supabase's and Vercel's Pro plans. The fee is due once, however many resources use it, and
some plans come with a credit that pays for the first part of the usage. The catalog lists
both (``accounts.yaml``, :class:`~stackweight.catalog.schema.AccountCharge`); a charge
applies when the stack holds a resource of one of its types.

The code never says which plan an account is on, so the plan is an assumed input of the
line item, and a fee whose price is not known is an unpriced line item, like any other cost.
Fees sit on the address ``adjustment.<provider>``, which belongs to no one resource. Credits
are applied by :class:`~stackweight.estimate.account.AccountPricing`, after free allowances.
"""

from __future__ import annotations

from decimal import Decimal

from stackweight.catalog import Catalog
from stackweight.catalog.schema import AccountCharge
from stackweight.estimate.account import AccountCredit
from stackweight.estimate.components import PricedComponent
from stackweight.estimate.inputs import EstimateGraph
from stackweight.estimate.model import LineItem, UnpricedReason
from stackweight.models.values import Source
from stackweight.pricing.matcher import select_price
from stackweight.pricing.selector import PriceSelector
from stackweight.pricing.source import PriceQuery, PriceSelection, PriceSource
from stackweight.providers import GLOBAL_REGION, provider_label

__all__ = ["ACCOUNT_FEE_ID", "account_charges", "global_price"]

ACCOUNT_FEE_ID = "adjustment:account_fee"


def global_price(
    provider: str, selector: PriceSelector, prices: PriceSource
) -> PriceSelection | None:
    """Return a price that holds everywhere, or ``None`` when the source has none.

    Args:
        provider: The provider.
        selector: The price; its filters hold no templates.
        prices: The price source.
    """
    query = PriceQuery(
        provider=provider,
        service=selector.service,
        region=GLOBAL_REGION,
        unit=selector.unit,
        filters=selector.filters,
        term=selector.term,
    )
    return select_price(prices.find(query), selector)


def account_charges(
    graph: EstimateGraph,
    catalog: Catalog,
    prices: PriceSource,
    excluded: frozenset[str] = frozenset(),
) -> tuple[list[PricedComponent], list[AccountCredit]]:
    """Return the fee line items and the credits of the plans the stack uses.

    Args:
        graph: The stack graph.
        catalog: Supplies the account charges.
        prices: The price source.
        excluded: Addresses toggled off in the scenario.
    """
    used = {r.type for a, r in graph.resources.items() if r.mode != "data" and a not in excluded}
    fees: list[PricedComponent] = []
    credited: list[AccountCredit] = []
    for provider, charge in catalog.account_charges():
        if used.isdisjoint(charge.applies_to):
            continue
        found = global_price(provider, charge.price, prices)
        if charge.kind == "fee":
            fees.append(_fee(provider, charge, found))
        elif found is not None:
            credited.append(AccountCredit(provider, charge, found))
    return fees, credited


def _fee(provider: str, charge: AccountCharge, price: PriceSelection | None) -> PricedComponent:
    first = price.tiers[0] if price is not None else None
    amount = first.usd_per_unit if first is not None else None
    selector = charge.price
    reason = None
    if first is None:
        wanted = ", ".join(f"{k}={v}" for k, v in sorted(selector.filters.items()))
        code = UnpricedReason.PRICE_NOT_FOUND.value
        reason = f"{code}: {selector.service} {{{wanted}}} in {GLOBAL_REGION}"
    item = LineItem(
        address=f"adjustment.{provider}",
        component_id=ACCOUNT_FEE_ID,
        category="fixed",
        quantity=Decimal(1),
        unit="month",
        unit_price_usd=amount,
        monthly_usd=amount,
        priced=amount is not None,
        reason=reason,
        price_skus=[first.sku] if first is not None else [],
        snapshot_id=first.snapshot_id if first is not None else None,
        input_sources={"plan": Source.ASSUMED},
        rule_id=f"{provider}.account.{charge.id}",
        label=f"{provider_label(provider)}: {charge.title}",
    )
    return PricedComponent(item, provider, selector.service)
