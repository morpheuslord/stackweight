"""Price one cost component: evaluate its condition and quantity, find its price, cost it.

Every failure becomes an unpriced line item with a reason; nothing is guessed or dropped.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Final, Literal

from stackweight.catalog.filters import cached_expression, render_filters, template_sources
from stackweight.catalog.schema import Bundle, CostComponent
from stackweight.estimate.model import Flow, LineItem, UnpricedReason
from stackweight.expr import ExpressionError
from stackweight.models.values import Source, Unknown
from stackweight.pricing.errors import TierError
from stackweight.pricing.lookup import find_price
from stackweight.pricing.matcher import tiered_cost
from stackweight.pricing.selector import PriceSelector
from stackweight.pricing.source import PricePoint, PriceQuery, PriceSource
from stackweight.units import HOURS_PER_MONTH

__all__ = [
    "ComponentRequest",
    "PricedComponent",
    "component_references",
    "price_component",
    "unpriced_component",
]

type Category = Literal["fixed", "usage", "hidden"]


@dataclass(frozen=True, slots=True)
class ComponentRequest:
    """What one component is priced for.

    Attributes:
        address: The resource address the line item belongs to.
        provider: The provider whose prices are used.
        region: The region the price must be in, or an ``Unknown``.
        activation: CEL inputs for ``when``, ``quantity`` and filter templates.
        sources: Where each input came from (see :func:`input_sources`).
        category: ``hidden`` for hidden-rule components; otherwise ``fixed`` or ``usage``
            follows the component's own category.
        rule_id: The hidden rule, when the component comes from one.
        flow: The flow a flow-scope rule prices.
    """

    address: str
    provider: str
    region: str | Unknown
    activation: Mapping[str, Any]
    sources: Mapping[str, Source]
    category: Category
    rule_id: str | None = None
    flow: Flow | None = None


@dataclass(frozen=True, slots=True)
class PricedComponent:
    """A line item and what the engine needs to adjust or rescale it later.

    Attributes:
        item: The line item.
        provider: The provider of the price.
        service: The price's service code.
        selector: The component's selector with its filter templates filled (``None`` when
            they could not be filled).
        region: The region priced in, when known.
        tiers: The price's tiers; empty when unpriced.
        scalable: Whether the quantity follows usage (it reads usage figures or prices a
            data flow), so the cost range scales it.
    """

    item: LineItem
    provider: str
    service: str
    selector: PriceSelector | None = None
    region: str | None = None
    tiers: list[PricePoint] = field(default_factory=list)
    scalable: bool = False


def component_references(component: CostComponent) -> frozenset[str]:
    """Return every dotted input path the component's expressions read.

    Raises:
        ExpressionError: When an expression does not compile.
    """
    sources = [component.quantity]
    if component.when:
        sources.append(component.when)
    for value in component.price.filters.values():
        sources.extend(template_sources(value))
    refs: set[str] = set()
    for source in sources:
        refs |= cached_expression(source).references
    return frozenset(refs)


_NUMBER: Final = re.compile(r"[0-9]{1,15}([.][0-9]{1,15})?")


def to_quantity(value: object) -> Decimal | None:
    """Return a CEL result as a non-negative finite ``Decimal``, or ``None`` when it is not one.

    A quantity read straight from the code can be a number written as text (``disk_size = "100"``).
    """
    if isinstance(value, str) and _NUMBER.fullmatch(value):
        value = float(value)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    # Figures reach expressions as doubles, so 730 hours come back as 730.0: keep them whole.
    whole = isinstance(value, int) or value.is_integer()
    number = Decimal(int(value)) if whole else Decimal(repr(value))
    return number if number >= 0 else None


def price_component(
    component: CostComponent, request: ComponentRequest, prices: PriceSource
) -> PricedComponent | None:
    """Price one component.

    Args:
        component: The catalog component.
        request: Where and for what it is priced.
        prices: The price source.

    Returns:
        The priced (or unpriced) component, or ``None`` when its ``when`` is false.
    """
    service = component.price.service
    scalable = _scalable(component, request)

    def unpriced(
        code: UnpricedReason, detail: str, quantity: Decimal | None = None
    ) -> PricedComponent:
        return unpriced_component(component, request, f"{code.value}: {detail}", quantity)

    try:
        if component.when:
            applies = cached_expression(component.when).evaluate(request.activation)
            if isinstance(applies, Unknown):
                return unpriced(UnpricedReason.UNKNOWN_INPUT, applies.reason_text())
            if applies is not True:
                return None
        raw = cached_expression(component.quantity).evaluate(request.activation)
        if isinstance(raw, Unknown):
            return unpriced(UnpricedReason.UNKNOWN_INPUT, raw.reason_text())
        quantity = to_quantity(raw)
        if quantity is None:
            return unpriced(UnpricedReason.INVALID_QUANTITY, f"quantity is {raw!r}")
        filters = render_filters(component.price.filters, request.activation)
    except ExpressionError as exc:
        missing = _missing_key(exc)
        if missing is not None:
            return unpriced(UnpricedReason.UNKNOWN_INPUT, missing)
        return unpriced(UnpricedReason.EXPRESSION_FAILED, str(exc))
    if isinstance(filters, Unknown):
        return unpriced(UnpricedReason.UNKNOWN_INPUT, filters.reason_text(), quantity)
    region = component.price.region or request.region
    if isinstance(region, Unknown):
        return unpriced(UnpricedReason.REGION_UNKNOWN, region.reason_text(), quantity)
    selector = component.price.model_copy(update={"filters": filters})
    query = PriceQuery(
        provider=request.provider,
        service=service,
        region=region,
        unit=selector.unit,
        filters=filters,
        term=selector.term,
    )
    found = find_price(prices, query, selector)
    selection, region = found if found is not None else (None, region)
    if selection is None and "not_published" in filters.values():
        detail = (
            "there is no published price to read; give one under services in the load definitions"
        )
        return unpriced(UnpricedReason.NOT_PUBLISHED, detail, quantity)
    if selection is None:
        detail = f"{service} {_describe(filters)} in {region}"
        return unpriced(UnpricedReason.PRICE_NOT_FOUND, detail, quantity)
    if component.bundle is not None:
        tiers = _bundle_tiers(
            component.bundle, selection.tiers[0], query, selector, request, prices
        )
        if isinstance(tiers, str):
            return unpriced(UnpricedReason.PRICE_NOT_FOUND, tiers, quantity)
        selection = selection.model_copy(update={"tiers": tiers})
    try:
        monthly = tiered_cost(quantity, selection.tiers)
    except TierError as exc:
        return unpriced(UnpricedReason.PRICE_TIERS, str(exc), quantity)
    first = selection.tiers[0]
    unit_price = (
        first.usd_per_unit if len(selection.tiers) == 1 or quantity == 0 else monthly / quantity
    )
    base_region = first.attributes.get("base_region")
    if base_region is not None and base_region != request.region:
        # The provider publishes one region's price only: say the region is assumed.
        request = replace(request, sources={**request.sources, "price_region": Source.ASSUMED})
    item = _item(
        component,
        request,
        quantity,
        unit_price,
        monthly,
        skus=[first.sku],
        alternatives=selection.alternatives,
        snapshot_id=first.snapshot_id,
    )
    return PricedComponent(
        item,
        request.provider,
        service,
        selector=selector,
        region=region,
        tiers=selection.tiers,
        scalable=scalable,
    )


def _bundle_tiers(
    bundle: Bundle,
    covered: PricePoint,
    query: PriceQuery,
    selector: PriceSelector,
    request: ComponentRequest,
    prices: PriceSource,
) -> list[PricePoint] | str:
    """Return the volume tiers of a bundle price, or what could not be found for them."""
    filters = render_filters(bundle.beyond, request.activation)
    if isinstance(filters, Unknown):
        return filters.reason_text()
    beyond = find_price(
        prices,
        query.model_copy(update={"filters": filters}),
        selector.model_copy(update={"filters": filters}),
    )
    if beyond is None:
        return f"{query.service} {_describe(filters)} in {query.region}"
    month = Decimal(request.activation.get("month_hours", HOURS_PER_MONTH)) / HOURS_PER_MONTH
    charged, covers = bundle.charged * month, bundle.covers * month
    rates = (
        (Decimal(0), charged, covered.usd_per_unit),
        (charged, covers, Decimal(0)),
        (covers, None, beyond[0].tiers[0].usd_per_unit),
    )
    return [
        covered.model_copy(update={"tier_start": start, "tier_end": end, "usd_per_unit": rate})
        for start, end, rate in rates
    ]


def unpriced_component(
    component: CostComponent,
    request: ComponentRequest,
    reason: str,
    quantity: Decimal | None = None,
) -> PricedComponent:
    """Return an unpriced line item for ``component`` with ``reason``."""
    item = _item(component, request, quantity, None, None, reason=reason)
    return PricedComponent(
        item, request.provider, component.price.service, scalable=_scalable(component, request)
    )


_MISSING_KEY: Final = re.compile(r'Key not found in map : "([^"]*)"')


def _missing_key(error: ExpressionError) -> str | None:
    """Say in plain words which input an expression did not find, or ``None``.

    An expression that reads ``attrs.instance_type`` when the code leaves it out fails with the
    key it missed, and so does a table lookup for a size the catalog does not list.
    """
    found = _MISSING_KEY.search(error.message)
    if found is None:
        return None
    name = found.group(1)
    if re.search(rf"\battrs\b.*\.{re.escape(name)}\b", error.source):
        return f"{name} is not set in the code"
    return f"the catalog does not list {name!r}"


def _scalable(component: CostComponent, request: ComponentRequest) -> bool:
    return bool(component.usage_keys) or request.flow is not None


def _item(
    component: CostComponent,
    request: ComponentRequest,
    quantity: Decimal | None,
    unit_price: Decimal | None,
    monthly: Decimal | None,
    *,
    reason: str | None = None,
    skus: list[str] | None = None,
    alternatives: list[str] | None = None,
    snapshot_id: str | None = None,
) -> LineItem:
    category: Category = request.category if request.category == "hidden" else component.category
    return LineItem(
        address=request.address,
        component_id=component.id,
        category=category,
        quantity=quantity,
        unit=component.unit,
        unit_price_usd=unit_price,
        monthly_usd=monthly,
        priced=monthly is not None,
        reason=reason,
        price_skus=skus or [],
        alternatives=alternatives or [],
        snapshot_id=snapshot_id,
        input_sources=dict(request.sources),
        rule_id=request.rule_id,
        flow=request.flow,
    )


def _describe(filters: Mapping[str, str]) -> str:
    return "{" + ", ".join(f"{k}={v}" for k, v in sorted(filters.items())) + "}"
