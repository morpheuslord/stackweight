"""Savings plans and reserved capacity as separate negative line items.

A commitment covers ``coverage_pct`` percent of the hours of each eligible component: a
priced, on-demand, hourly component of a resource (not a hidden-rule item) for the
commitment's provider. For each one the engine asks the price source for the same price with
the commitment's term and the provider's term attributes, and adds a line item
``adjustment:<kind>`` on that resource equal to the covered hours times the difference
between the commitment's hourly rate and the on-demand rate. Components without a
commitment price get no line; if none of a provider's eligible components has one, a single
unpriced line ``adjustment.<provider>`` says so, so a commitment is never applied silently.

Term attributes, as each provider's price list writes them:

- AWS (Price List Bulk API CSV columns): ``LeaseContractLength`` (``1yr``/``3yr``),
  ``PurchaseOption`` (``No Upfront``, ``Partial Upfront``, ``All Upfront``) and
  ``OfferingClass`` ``standard``. An upfront fee is a row in unit ``Quantity`` and is spread
  over the term's hours. AWS Savings Plans rates are not in snapshots yet.
- Azure (Retail Prices API): ``reservationTerm`` (``1 Year``/``3 Years``); a reservation
  price is for the whole term and is spread over its hours. Savings plan rows carry
  ``savingsPlanTerm`` and are hourly. Azure prices do not depend on the payment option.
- GCP (Cloud Billing Catalog): committed use SKUs have ``usageType`` ``Commit1Yr`` or
  ``Commit3Yr`` and are hourly. GCP has no savings plan term in its catalog.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from decimal import Decimal

from stackweight.estimate.adjustments import Commitment
from stackweight.estimate.components import PricedComponent
from stackweight.estimate.model import LineItem, UnpricedReason
from stackweight.pricing.matcher import select_price
from stackweight.pricing.selector import PriceSelector
from stackweight.pricing.source import PricePoint, PriceQuery, PriceSource
from stackweight.units import HOURS_PER_MONTH

__all__ = ["HOUR_UNITS", "commitment_components", "term_filters"]

HOUR_UNITS = frozenset({"hour", "hours", "hr", "hrs"})
"""Component units counted as hours when deciding what a commitment covers."""

_UPFRONT_UNIT = "Quantity"
_AWS_PAYMENT = {
    "no_upfront": "No Upfront",
    "partial_upfront": "Partial Upfront",
    "all_upfront": "All Upfront",
}
_HUNDRED = Decimal(100)


def term_filters(commitment: Commitment) -> dict[str, str] | None:
    """Return the price attributes that select ``commitment``'s term.

    Returns:
        The attributes, or ``None`` when the provider's price list has no such term.
    """
    years = commitment.term_years
    if commitment.provider == "aws":
        if commitment.kind == "savings_plan":
            return None
        return {
            "LeaseContractLength": f"{years}yr",
            "PurchaseOption": _AWS_PAYMENT[commitment.payment],
            "OfferingClass": "standard",
        }
    label = "1 Year" if years == 1 else "3 Years"
    if commitment.provider == "azure":
        key = "reservationTerm" if commitment.kind == "reserved" else "savingsPlanTerm"
        return {key: label}
    if commitment.kind == "reserved":
        return {"usageType": f"Commit{years}Yr"}
    return None


def _eligible(pc: PricedComponent, provider: str) -> bool:
    item = pc.item
    return (
        pc.provider == provider
        and item.priced
        and item.category != "hidden"
        and pc.selector is not None
        and pc.selector.term == "on_demand"
        and pc.region is not None
        and item.unit.lower() in HOUR_UNITS
        and item.quantity is not None
        and item.quantity > 0
        and not item.component_id.startswith("adjustment:")
    )


def commitment_components(
    components: Iterable[PricedComponent],
    commitments: Iterable[Commitment],
    prices: PriceSource,
) -> list[PricedComponent]:
    """Return the line items for ``commitments`` over the priced ``components``.

    Args:
        components: Priced components of the estimate.
        commitments: The project's commitments.
        prices: The price source to read commitment rates from.
    """
    priced = list(components)
    out: list[PricedComponent] = []
    for commitment in commitments:
        eligible = [pc for pc in priced if _eligible(pc, commitment.provider)]
        filters = term_filters(commitment)
        lines = (
            [line for pc in eligible if (line := _line(pc, commitment, filters, prices))]
            if filters is not None
            else []
        )
        if eligible and not lines:
            out.append(_not_found(commitment, len(eligible), filters is None))
        out.extend(lines)
    return out


def _line(
    pc: PricedComponent,
    commitment: Commitment,
    filters: dict[str, str],
    prices: PriceSource,
) -> PricedComponent | None:
    item = pc.item
    if (
        pc.selector is None
        or pc.region is None
        or item.quantity is None
        or item.monthly_usd is None
        or not pc.tiers
    ):
        return None
    od_unit = pc.tiers[0].unit
    wanted = {**pc.selector.filters, **filters}
    query = PriceQuery(
        provider=pc.provider,
        service=pc.service,
        region=pc.region,
        unit=None,
        filters=wanted,
        term=commitment.kind,
    )
    candidates = prices.find(query)
    selector = pc.selector.model_copy(
        update={"filters": wanted, "term": commitment.kind, "unit": od_unit}
    )
    hourly = select_price(candidates, selector)
    if hourly is None:
        return None
    hours_in_term = Decimal(commitment.term_years * 12 * HOURS_PER_MONTH)
    rate = hourly.tiers[0].usd_per_unit
    if commitment.provider == "azure" and commitment.kind == "reserved":
        rate = rate / hours_in_term
    skus = [hourly.tiers[0].sku]
    upfront = _upfront(candidates, selector.model_copy(update={"unit": _UPFRONT_UNIT}))
    if upfront is not None:
        rate += upfront.usd_per_unit / hours_in_term
        skus.append(upfront.sku)
    covered = item.quantity * commitment.coverage_pct / _HUNDRED
    on_demand_rate = item.monthly_usd / item.quantity
    line = item.model_copy(
        update={
            "component_id": f"adjustment:{commitment.kind}",
            "category": "fixed",
            "quantity": covered,
            "unit_price_usd": rate,
            "monthly_usd": covered * (rate - on_demand_rate),
            "price_skus": sorted(set(skus)),
            "alternatives": hourly.alternatives,
            "snapshot_id": hourly.tiers[0].snapshot_id,
            "rule_id": None,
        }
    )
    return replace(pc, item=line, tiers=[], scalable=False)


def _upfront(candidates: list[PricePoint], selector: PriceSelector) -> PricePoint | None:
    found = select_price(candidates, selector)
    return found.tiers[0] if found is not None else None


def _not_found(commitment: Commitment, eligible: int, no_term: bool) -> PricedComponent:
    kind = commitment.kind
    detail = (
        f"{commitment.provider} price lists have no {kind} term"
        if no_term
        else f"no {kind} prices for any of {eligible} eligible components"
    )
    item = LineItem(
        address=f"adjustment.{commitment.provider}",
        component_id=f"adjustment:{kind}",
        category="fixed",
        quantity=None,
        unit="hour",
        unit_price_usd=None,
        monthly_usd=None,
        priced=False,
        reason=f"{UnpricedReason.COMMITMENT_PRICE_NOT_FOUND.value}: {detail}",
    )
    return PricedComponent(item, commitment.provider, "adjustment")
