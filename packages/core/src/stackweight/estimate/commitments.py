"""Savings plans and reserved capacity as separate negative line items.

A commitment covers ``coverage_pct`` percent of the hours of each eligible component: a
priced, on-demand, hourly component of a resource (not a hidden-rule item) for the
commitment's provider. For each one the engine asks the price source for the same price with
the commitment's term and the provider's term attributes, and adds a line item
``adjustment:<kind>`` on that resource equal to the covered hours times the difference
between the commitment's hourly rate and the on-demand rate. Components without a
commitment price get no line; if none of a provider's eligible components has one, a single
unpriced line ``adjustment.<provider>`` says so, so a commitment is never applied silently.

A commitment is paid for whether it is used or not. With ``used_pct`` below 100, the hours it
covers carry the unused ones too: covering 100 hours with a commitment that is 80% used means
125 committed hours are paid. A commitment used too little costs more than it saves, and its
line is then above zero.

Term attributes, as each provider's price list writes them:

- AWS (Price List Bulk API): ``leaseContractLength`` (``1yr``/``3yr``),
  ``purchaseOption`` (``No Upfront``, ``Partial Upfront``, ``All Upfront``) and
  ``offeringClass`` ``standard``. An upfront fee is a row in unit ``Quantity`` and is spread
  over the term's hours. Compute Savings Plans rates are filed under a service of their own
  (``AWSComputeSavingsPlan``), each with the on-demand SKU that it discounts. A rate is the whole
  hourly price for every payment option. Without that service in the price file a plan needs its
  ``discount_pct``.
- Azure (Retail Prices API): ``reservationTerm`` (``1 Year``/``3 Years``); a reservation
  price is for the whole term and is spread over its hours. Savings plan rows carry
  ``savingsPlanTerm`` and are hourly. Azure prices do not depend on the payment option.
- GCP (Cloud Billing Catalog): committed use SKUs have ``usageType`` ``Commit1Yr`` or
  ``Commit3Yr`` and are hourly. They carry names of their own (``Commitment v1: E2 Cpu in``),
  which the catalog's ``commitments.yaml`` gives for each on-demand price. GCP has no savings
  plan term in its catalog; a flexible commitment needs its ``discount_pct``.

A commitment with a ``discount_pct`` takes that percentage off the covered share of every
machine hour instead: virtual machines, containers billed by vCPU, and for ``reserved`` also
databases, caches and search nodes. Addresses, gateways and storage are never covered.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import replace
from decimal import Decimal
from typing import Final

from stackweight.catalog.schema import CommitmentName
from stackweight.estimate.adjustments import Commitment
from stackweight.estimate.components import PricedComponent
from stackweight.estimate.model import LineItem, UnpricedReason
from stackweight.pricing.matcher import filters_match, select_price
from stackweight.pricing.selector import PriceSelector
from stackweight.pricing.services import SAVINGS_PLANS
from stackweight.pricing.source import PricePoint, PriceQuery, PriceSource
from stackweight.units import HOURS_PER_MONTH

__all__ = ["HOUR_UNITS", "commitment_components", "term_filters"]

HOUR_UNITS = frozenset(
    {"hour", "hours", "hr", "hrs"}
    | {"vcpu-hour", "vcpu-hours", "vcore-hour", "gib-hour", "gb-hour", "gpu-hour"}
)
"""Component units counted as hours when deciding what a commitment covers."""

_UPFRONT_UNIT = "Quantity"
_AWS_PAYMENT = {
    "no_upfront": "No Upfront",
    "partial_upfront": "Partial Upfront",
    "all_upfront": "All Upfront",
}
_HUNDRED = Decimal(100)

# What a savings plan or a reservation covers, by the price's own words: AWS usage types,
# Google Cloud SKU descriptions, Azure service names.
_MACHINES: Final = {
    "aws": re.compile(r"BoxUsage|DedicatedUsage|Fargate-(?!Ephemeral)"),
    "azure": re.compile(r"^Virtual Machines"),
    "gcp": re.compile(r"^(?!Spot).*(Instance (Core|Ram)|Compute optimized (Core|Ram))"),
}
_DATABASES: Final = {
    "aws": re.compile(r"InstanceUsage|Multi-AZ\w*Usage|MirrorUsage|NodeUsage|ESInstance|Node:"),
    "azure": re.compile(r"^(SQL Database|Azure Database|Azure Cosmos DB|Redis Cache)"),
    "gcp": re.compile(r"^Cloud SQL .*(vCPU|RAM)|^Redis Capacity|AlloyDB Instance"),
}
_AZURE_SPOT: Final = re.compile(r"Spot|Low Priority")
_AZURE_SERVERLESS: Final = re.compile(r"Serverless")
"""Machines and databases sold in ways that no reservation covers."""
_NAMED_BY: Final = {"aws": "usagetype", "azure": "serviceName", "gcp": "description"}


def term_filters(commitment: Commitment) -> dict[str, str] | None:
    """Return the price attributes that select ``commitment``'s term.

    Returns:
        The attributes, or ``None`` when the provider's price list has no such term.
    """
    years = commitment.term_years
    if commitment.provider == "aws":
        term = {
            "leaseContractLength": f"{years}yr",
            "purchaseOption": _AWS_PAYMENT[commitment.payment],
        }
        return term if commitment.kind == "savings_plan" else {**term, "offeringClass": "standard"}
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


def _covered_machine(pc: PricedComponent, commitment: Commitment) -> bool:
    attributes = pc.tiers[0].attributes if pc.tiers else {}
    text = attributes.get(_NAMED_BY[commitment.provider]) or pc.service
    if _AZURE_SPOT.search(attributes.get("skuName", "")):
        return False  # what is sold as spot is sold at its own rate, with no other discount
    if _MACHINES[commitment.provider].search(text):
        return True
    if _AZURE_SERVERLESS.search(attributes.get("productName", "")):
        return False
    return commitment.kind == "reserved" and bool(_DATABASES[commitment.provider].search(text))


def commitment_components(
    components: Iterable[PricedComponent],
    commitments: Iterable[Commitment],
    prices: PriceSource,
    names: Sequence[tuple[str, CommitmentName]] = (),
) -> tuple[list[PricedComponent], dict[tuple[str, str], Decimal]]:
    """Return the line items for ``commitments`` over the priced ``components``.

    Args:
        components: Priced components of the estimate.
        commitments: The project's commitments.
        prices: The price source to read commitment rates from.
        names: Where price lists file committed rates under a name of their own, with the
            provider.

    Returns:
        The lines, and the percentage of each component they cover, by address and component.
    """
    priced = list(components)
    out: list[PricedComponent] = []
    covered: dict[tuple[str, str], Decimal] = {}
    for commitment in commitments:
        eligible = [pc for pc in priced if _eligible(pc, commitment.provider)]
        filters = term_filters(commitment)
        renamed = [name for provider, name in names if provider == commitment.provider]
        lines: list[PricedComponent] = []
        for pc in eligible:
            line = None
            if commitment.discount_pct is not None:
                line = _agreed(pc, commitment, commitment.discount_pct)
            elif filters is not None:
                line = _line(pc, commitment, _filters(pc, filters, renamed), prices)
            if line is not None:
                lines.append(line)
                key = (pc.item.address, pc.item.component_id)
                covered[key] = covered.get(key, Decimal(0)) + commitment.coverage_pct
        if eligible and not lines and commitment.discount_pct is None:
            out.append(_not_found(commitment, len(eligible), filters is None))
        out.extend(lines)
    return out, covered


def _filters(
    pc: PricedComponent, term: dict[str, str], names: Iterable[CommitmentName]
) -> dict[str, str]:
    """Return the filters of ``pc``'s committed rate: its own, or those of its other name."""
    own = pc.selector.filters if pc.selector is not None else {}
    for name in names:
        if name.service == pc.service and filters_match(pc.tiers[0].attributes, name.price):
            shared = {key: pc.tiers[0].attributes[key] for key in name.keep}
            own = {**shared, **name.commitment}
            break
    return {**own, **term}


def _paid(rate: Decimal, commitment: Commitment) -> Decimal:
    """Return what a used hour costs when it carries its share of the unused ones."""
    if commitment.used_pct == _HUNDRED:
        return rate
    return rate * _HUNDRED / commitment.used_pct


def _agreed(
    pc: PricedComponent, commitment: Commitment, percent: Decimal
) -> PricedComponent | None:
    """Return the line of a commitment whose percentage the person gave."""
    item = pc.item
    if item.quantity is None or item.monthly_usd is None or not _covered_machine(pc, commitment):
        return None
    covered = item.quantity * commitment.coverage_pct / _HUNDRED
    rate = item.monthly_usd / item.quantity
    committed = _paid(rate * (_HUNDRED - percent) / _HUNDRED, commitment)
    line = item.model_copy(
        update={
            "component_id": f"adjustment:{commitment.kind}",
            "category": "fixed",
            "quantity": covered,
            "unit_price_usd": committed,
            "monthly_usd": covered * (committed - rate),
            "price_skus": [],
            "alternatives": [],
            "rule_id": None,
        }
    )
    return replace(pc, item=line, tiers=[], scalable=False)


def _line(
    pc: PricedComponent,
    commitment: Commitment,
    wanted: dict[str, str],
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
    od_unit: str | None = pc.tiers[0].unit
    service = pc.service
    if (commitment.provider, commitment.kind) == ("aws", "savings_plan"):
        service, od_unit = SAVINGS_PLANS, None
        term = term_filters(commitment) or {}
        wanted = {"discountedSku": pc.tiers[0].sku.split(".", 1)[0], **term}
    query = PriceQuery(
        provider=pc.provider,
        service=service,
        region=pc.region,
        unit=None,
        filters=wanted,
        term=commitment.kind,
    )
    candidates = prices.find(query)
    selector = pc.selector.model_copy(
        update={
            "filters": wanted,
            "service": service,
            "term": commitment.kind,
            "unit": od_unit,
            "tie_break": [],
        }
        if service != pc.service
        else {"filters": wanted, "term": commitment.kind, "unit": od_unit}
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
    rate = _paid(rate, commitment)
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
    detail = f"no {kind} prices for any of {eligible} eligible components"
    if no_term:
        detail = (
            f"{commitment.provider} price lists have no {kind} term; give the plan's discount_pct"
        )
    elif (commitment.provider, kind) == ("aws", "savings_plan"):
        detail += f"; add the service {SAVINGS_PLANS} to the prices or give the plan's discount_pct"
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
