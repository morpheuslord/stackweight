"""Cheaper ways to pay for part of the bill, shown next to the estimate, not in its totals.

- **Flat-rate plans** (catalog ``plans.yaml``). For each resource with plans, the cheapest
  plan whose limits its usage fits (every limit's usage figure known and at or under the
  limit) is offered when it costs less than the pay-as-you-go lines it replaces. Those lines
  must all be priced.
- **Cheaper settings** (catalog ``swaps.yaml``, see :mod:`stackweight.estimate.swaps`).
- **S3 gateway endpoint** (AWS). Traffic from private subnets to S3 through a NAT gateway
  pays NAT processing; a gateway endpoint for S3 is free and takes that traffic off the
  gateway. Offered on each NAT gateway that processes S3 traffic when the stack declares no
  S3 endpoint. The saving counts the processing only, not the cross-zone legs to the gateway,
  which an endpoint also removes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Final

from stackweight.catalog import Catalog
from stackweight.catalog.activation import plain_value
from stackweight.catalog.schema import FlatRatePlan
from stackweight.estimate.account_charges import global_price
from stackweight.estimate.inputs import EstimateGraph
from stackweight.estimate.memo import PricingMemo
from stackweight.estimate.model import ZERO, Alternative, LineItem, UsageMap
from stackweight.estimate.swaps import Reprice, swaps
from stackweight.models.values import Unknown
from stackweight.pricing.source import PriceSource

__all__ = ["alternatives"]

_NAT_RULE: Final = "aws.nat_data_processing"
_GATEWAY_TARGETS: Final = frozenset({"aws_s3_bucket"})
_ENDPOINT_ID: Final = "aws.s3_gateway_endpoint"
_ENDPOINT_REFERENCE: Final = (
    "https://docs.aws.amazon.com/vpc/latest/privatelink/vpc-endpoints-s3.html"
)


def alternatives(
    graph: EstimateGraph,
    usage: UsageMap,
    items: Sequence[LineItem],
    catalog: Catalog,
    prices: PriceSource,
    excluded: frozenset[str] = frozenset(),
    reprice: Reprice | None = None,
    memo: PricingMemo | None = None,
) -> list[Alternative]:
    """Return the alternatives for an estimate's line items (see the module docstring).

    Without ``reprice`` no cheaper settings are looked for. ``memo`` holds what pricing already
    read of the graph's resources.
    """
    memo = memo if memo is not None else PricingMemo()
    by_address: dict[str, list[LineItem]] = {}
    for item in items:
        by_address.setdefault(item.address, []).append(item)
    out: list[Alternative] = []
    for address in sorted(graph.resources):
        resource = graph.resources[address]
        if resource.mode == "data" or address in excluded:
            continue
        plans = _priced(resource.provider, catalog.plans(resource.type), prices)
        if plans:
            found = _plan(address, plans, usage.get(address, {}), by_address.get(address, []))
            if found is not None:
                out.append(found)
        if reprice is not None and catalog.swaps(resource.type):
            day = memo.outcomes.day(prices, resource.provider)
            attrs = memo.facts_of(resource, graph).attrs
            out.extend(swaps(resource, attrs, catalog, day, reprice))
    out.extend(_s3_endpoint(graph, items, excluded))
    return out


def _priced(
    provider: str, plans: Sequence[FlatRatePlan], prices: PriceSource
) -> list[tuple[Decimal, FlatRatePlan]]:
    """Return the plans whose price is known with it, cheapest first."""
    out: list[tuple[Decimal, FlatRatePlan]] = []
    for plan in plans:
        amount = plan.monthly_usd
        if plan.price is not None:
            found = global_price(provider, plan.price, prices)
            amount = found.tiers[0].usd_per_unit if found is not None else None
        if amount is not None:
            out.append((amount, plan))
    return sorted(out, key=lambda p: (p[0], p[1].id))


def _replaced(plan: FlatRatePlan, item: LineItem) -> bool:
    return item.category != "hidden" and any(
        item.component_id == prefix or item.component_id.startswith(prefix + "_")
        for prefix in plan.replaces
    )


def _fits(plan: FlatRatePlan, figures: Mapping[str, float | Unknown]) -> bool:
    for key, limit in plan.limits.items():
        value = figures.get(key)
        if isinstance(value, Unknown) or value is None or value > limit:
            return False
    return True


def _plan(
    address: str,
    plans: Sequence[tuple[Decimal, FlatRatePlan]],
    figures: Mapping[str, float | Unknown],
    items: Sequence[LineItem],
) -> Alternative | None:
    for amount, plan in plans:  # cheapest first
        if not _fits(plan, figures):
            continue
        replaced = [i for i in items if _replaced(plan, i)]
        if not replaced or any(i.monthly_usd is None for i in replaced):
            return None
        current = sum((i.monthly_usd or ZERO for i in replaced), ZERO)
        if amount >= current:
            return None
        return Alternative(
            id=plan.id,
            address=address,
            title=plan.title,
            monthly_usd=amount,
            replaces_usd=current,
            saving_usd=current - amount,
            replaces=sorted({i.component_id for i in replaced}),
            explanation=plan.explanation,
            reference=str(plan.reference),
        )
    return None


def _has_s3_endpoint(graph: EstimateGraph, excluded: frozenset[str]) -> bool:
    for address, resource in graph.resources.items():
        if resource.type != "aws_vpc_endpoint" or address in excluded:
            continue
        name = resource.attributes.get("service_name")
        value = plain_value(name) if name is not None else None
        if not isinstance(value, str) or value.endswith(".s3"):
            return True  # an S3 endpoint, or one whose service is not known
    return False


def _s3_endpoint(
    graph: EstimateGraph, items: Sequence[LineItem], excluded: frozenset[str]
) -> list[Alternative]:
    if _has_s3_endpoint(graph, excluded):
        return []
    by_gateway: dict[str, list[LineItem]] = {}
    for item in items:
        flow = item.flow
        if item.rule_id != _NAT_RULE or flow is None or flow.via is None:
            continue
        target = graph.resources.get(flow.target)
        if target is not None and target.type in _GATEWAY_TARGETS and item.monthly_usd:
            by_gateway.setdefault(flow.via, []).append(item)
    out: list[Alternative] = []
    for gateway, found in sorted(by_gateway.items()):
        saving = sum((i.monthly_usd or ZERO for i in found), ZERO)
        if saving <= ZERO:
            continue
        out.append(
            Alternative(
                id=_ENDPOINT_ID,
                address=gateway,
                title="S3 gateway endpoint",
                monthly_usd=Decimal(0),
                replaces_usd=saving,
                saving_usd=saving,
                replaces=sorted({i.component_id for i in found}),
                explanation=(
                    "Traffic to S3 from private subnets goes through the NAT gateway and pays "
                    "NAT processing. A gateway endpoint for S3 is free and keeps that traffic "
                    "off the gateway; the cross-zone legs to the gateway go too."
                ),
                reference=_ENDPOINT_REFERENCE,
            )
        )
    return out
