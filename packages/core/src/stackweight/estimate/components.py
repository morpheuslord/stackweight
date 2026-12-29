"""Price one cost component: evaluate its condition and quantity, find its price, cost it.

Every failure becomes an unpriced line item with a reason; nothing is guessed or dropped.

A stack repeats itself: forty instances of one group ask the same component for the same price.
Expressions see nothing but the paths they name, so a component gives the same result for the
same values at those paths. :class:`Outcomes` keeps the results by component and values, and a
resource that asks again gets its own line item from the first one.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from functools import cached_property
from typing import Any, Final, Literal

from stackweight.catalog.filters import (
    cached_expression,
    render_filters,
    render_value,
    template_sources,
)
from stackweight.catalog.schema import Bundle, CostComponent, CostModel, HiddenRule
from stackweight.estimate.inputs import ResourceFacts
from stackweight.estimate.machine import INSTANCE_TYPE_ATTRIBUTES
from stackweight.estimate.model import Flow, LineItem, UnpricedReason
from stackweight.expr import ExpressionError
from stackweight.models.values import Source, Unknown
from stackweight.pricing.day import pricing_day
from stackweight.pricing.errors import TierError
from stackweight.pricing.lookup import find_price
from stackweight.pricing.matcher import tiered_cost
from stackweight.pricing.selector import PriceSelector
from stackweight.pricing.source import PricePoint, PriceQuery, PriceSelection, PriceSource
from stackweight.pricing.units import tiers_in_unit
from stackweight.providers import region_code
from stackweight.units import HOURS_PER_MONTH, NUMBER_TEXT

__all__ = [
    "ComponentPlan",
    "ComponentRequest",
    "Outcomes",
    "PoolKey",
    "PricedComponent",
    "component_references",
    "price_component",
    "unpriced_component",
    "with_item",
]

type PoolKey = tuple[str, str, str, str, str]
"""Provider, region, SKU, price unit and quantity unit."""
type Category = Literal["fixed", "usage", "hidden"]
_CHINA: Final = {"aws": "cn-", "azure": "china"}
"""How the regions of the clouds sold apart in China begin."""
_CATEGORY_ORDER: Final = {"fixed": 0, "usage": 1, "hidden": 2}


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
        no_allowance: Whether no free allowance covers it, whatever its price.
        order: Where the line item goes in the estimate.
        pool: The account-wide price it shares tiers with (see
            :mod:`stackweight.estimate.account`), or ``None`` when it has no tiers to share.
    """

    item: LineItem
    provider: str
    service: str
    selector: PriceSelector | None = None
    region: str | None = None
    tiers: list[PricePoint] = field(default_factory=list)
    scalable: bool = False
    no_allowance: bool = False
    order: tuple[str, bool, int, str, str, str] = field(init=False, compare=False, repr=False)
    pool: PoolKey | None = field(init=False, compare=False, repr=False)

    def __post_init__(self) -> None:
        """Work out order and pool once: a sweep settles the same components at every point."""
        item = self.item
        flow = item.flow
        order = (
            item.address,
            item.component_id.startswith("adjustment:"),
            _CATEGORY_ORDER[item.category],
            item.rule_id or "",
            item.component_id,
            f"{flow.source}>{flow.target}>{flow.via or ''}" if flow is not None else "",
        )
        object.__setattr__(self, "order", order)
        pool = None
        known = item.quantity is not None and item.monthly_usd is not None
        if self.tiers and item.priced and known and not order[1]:
            first = self.tiers[0]
            pool = (self.provider, self.region or "", first.sku, first.unit, item.unit)
        object.__setattr__(self, "pool", pool)


def component_references(component: CostComponent) -> frozenset[str]:
    """Return every dotted input path the component's expressions read.

    Raises:
        ExpressionError: When an expression does not compile.
    """
    sources = [component.quantity, *component.conditions.values()]
    for value in (*component.price.filters.values(), component.price.region or ""):
        sources.extend(template_sources(value))
    refs: set[str] = set()
    for source in sources:
        refs |= cached_expression(source).references
    return frozenset(refs)


class ComponentPlan:
    """What pricing works out about a component from the catalog alone, kept between resources."""

    def __init__(self, component: CostComponent) -> None:
        """Plan for ``component``."""
        self.component = component

    @cached_property
    def reads_spec(self) -> bool:
        """Whether an expression reads the machine's published size."""
        references = _with_condition(self.component, None)
        return any(r == "spec" or r.startswith("spec.") for r in references)

    @cached_property
    def asked(self) -> tuple[tuple[str, ...], ...] | None:
        """The paths that decide the result, or ``None`` when an expression does not compile.

        The component's lookup tables and ``unit_bytes`` belong to it and never differ.
        """
        bundle = self.component.bundle
        try:
            read = component_references(self.component)
            for value in bundle.beyond.values() if bundle is not None else ():
                for source in template_sources(value):
                    read |= cached_expression(source).references
        except ExpressionError:
            return None
        if bundle is not None:
            read |= {"month_hours"}
        return tuple(
            tuple(path.split("."))
            for path in sorted(read)
            if path.split(".", 1)[0] not in ("tables", "unit_bytes")
        )


class GroupPlan:
    """What pricing works out about the components of one cost model or hidden-cost rule.

    Attributes:
        usage_keys: The usage figures the components need, sorted.
        reads_spec: Whether any of them reads the machine's published size.
        references: Per component, the paths its line item names as inputs: what it reads and
            what the rule's condition does.
        attributes: The attributes any of their expressions reads, sorted; ``None`` when that
            cannot be told because one reads them all or does not compile.
    """

    def __init__(
        self,
        components: Sequence[ComponentPlan],
        condition: str | None = None,
        others: Iterable[str | None] = (),
    ) -> None:
        """Plan for ``components``, which apply under ``condition``.

        ``others`` are more conditions that decide which line items there are.
        """
        self.usage_keys = sorted({k for p in components for k in p.component.usage_keys})
        self.reads_spec = any(p.reads_spec for p in components)
        self.references = [_with_condition(p.component, condition) for p in components]
        paths = [p.asked for p in components]
        try:
            paths += [
                tuple(tuple(r.split(".")) for r in cached_expression(text).references)
                for text in (condition, *others)
                if text is not None
            ]
        except ExpressionError:
            paths.append(None)
        self.attributes = _attributes_named(paths, spec=self.reads_spec)


def _attributes_named(
    paths: Iterable[tuple[tuple[str, ...], ...] | None], *, spec: bool
) -> tuple[str, ...] | None:
    """Return the attributes ``paths`` read; ``spec`` comes from those that name a machine."""
    out: set[str] = set()
    if spec:
        named = (name for names in INSTANCE_TYPE_ATTRIBUTES.values() for name in names)
        out.update(name.split(".", 1)[0] for name in named)
    for group in paths:
        for path in group if group is not None else (("attrs",),):
            inner = path[1:] if path[0] == "resource" else path
            if inner[:1] == ("attrs",) and len(inner) > 1:
                out.add(inner[1])
            elif not inner or inner[0] == "attrs":
                return None
    return tuple(sorted(out))


def _with_condition(component: CostComponent, condition: str | None) -> frozenset[str]:
    try:
        asked = cached_expression(condition).references if condition is not None else frozenset()
        return component_references(component) | asked
    except ExpressionError:
        return frozenset()


type _Lookup = tuple[PriceSelection, str] | None
type _Outcome = tuple[PricedComponent, bool] | None
"""A priced component and whether its price's region is assumed; ``None`` when it sits out."""


class Outcomes:
    """Results of components by the values they read, for one catalog and one price source.

    It lives as long as one evaluation, whose prices, catalog and month do not change, and holds
    at most one entry for each component of each resource priced.
    """

    def __init__(self) -> None:
        """Start empty."""
        self._plans: dict[int, ComponentPlan] = {}
        self._groups: dict[int, tuple[object, GroupPlan]] = {}
        self._priced: dict[tuple[object, ...], _Outcome] = {}
        self._lookups: dict[tuple[object, ...], _Lookup] = {}
        self._days: dict[str, str] = {}
        self._alike: dict[tuple[object, ...], list[PricedComponent]] = {}

    def plan(self, component: CostComponent) -> ComponentPlan:
        """Return the plan of ``component``."""
        # The plan holds the component, so its id is not used again while the entry exists.
        found = self._plans.get(id(component))
        if found is None:
            found = self._plans[id(component)] = ComponentPlan(component)
        return found

    def group(self, of: CostModel | HiddenRule) -> GroupPlan:
        """Return the plan of a cost model's or a rule's components."""
        found = self._groups.get(id(of))
        if found is None:
            components = [self.plan(c) for c in of.components]
            plan = (
                GroupPlan(components, of.when, [of.unless])
                if isinstance(of, HiddenRule)
                else GroupPlan(components, None, [gap.when for gap in of.gaps])
            )
            found = self._groups[id(of)] = (of, plan)  # keeps the id taken, as in plan()
        return found[1]

    def day(self, prices: PriceSource, provider: str) -> str:
        """Return the day ``provider`` is priced for, the same for the whole evaluation."""
        found = self._days.get(provider)
        if found is None:
            found = self._days[provider] = pricing_day(prices, provider)
        return found

    def price(
        self, component: CostComponent, request: ComponentRequest, prices: PriceSource
    ) -> PricedComponent | None:
        """Price ``component`` for ``request``; see :func:`price_component`."""
        asked = self.plan(component).asked
        if asked is None:
            return price_component(component, request, prices, self)
        key = (
            id(component),
            request.provider,
            request.region,
            request.flow is None,
            *(_seen(request.activation, path) for path in asked),
        )
        if key in self._priced:
            kept = self._priced[key]
            return _again(kept, request) if kept is not None else None
        priced = price_component(component, request, prices, self)
        self._priced[key] = (
            (priced, priced.item.input_sources.keys() != request.sources.keys())
            if priced is not None
            else None
        )
        return priced

    def for_one_like(
        self,
        groups: Sequence[CostModel | HiddenRule],
        facts: ResourceFacts,
        figures: tuple[tuple[str, str], ...],
        build: Callable[[], list[PricedComponent]],
    ) -> list[PricedComponent]:
        """Return the line items of ``groups`` for a resource, from one just like it if any.

        The instances of a group and the zones of a network differ in names and tags. Two
        resources are alike when nothing the groups read tells them apart: the attributes they
        name, the place and the usage figures.

        Args:
            groups: The cost model, or the hidden-cost rules, that apply to the resource's type.
            facts: The resource.
            figures: Its usage figures, as :func:`~stackweight.estimate.memo.usage_key` has them.
            build: Prices the resource.
        """
        read: set[str] = set()
        for group in groups:
            attributes = self.group(group).attributes
            if attributes is None:
                return build()
            read.update(attributes)
        key = (*(id(g) for g in groups), facts.shape(sorted(read)), figures)
        address = facts.resource.address
        kept = self._alike.get(key)
        if kept is not None:
            return [_moved(priced, address) for priced in kept]
        found = build()
        # A reason that names the resource (a usage figure it lacks) is its own.
        if not any(address in (pc.item.reason or "") for pc in found):
            self._alike[key] = found
        return found

    def find(self, prices: PriceSource, query: PriceQuery, selector: PriceSelector) -> _Lookup:
        """Return what :func:`~stackweight.pricing.lookup.find_price` finds."""
        key = (
            query.provider,
            query.service,
            query.region,
            query.unit,
            query.term,
            selector.region,
            tuple(selector.tie_break),
            tuple(query.filters.items()),
        )
        if key not in self._lookups:
            self._lookups[key] = find_price(prices, query, selector)
        return self._lookups[key]


def _seen(activation: Mapping[str, Any], path: tuple[str, ...]) -> object:
    """Return what an expression that names ``path`` can tell about it, as a key.

    Text stays as it is and everything else becomes its ``repr`` in a tuple, which keeps ``1``,
    ``True`` and ``"1"`` apart. A path that ends early keeps where it did.
    """
    current: object = activation
    for depth, segment in enumerate(path):
        if not isinstance(current, Mapping):
            return depth, repr(current)
        if segment not in current:
            return depth
        current = current[segment]
    return current if isinstance(current, str) else (repr(current),)


def _moved(priced: PricedComponent, address: str) -> PricedComponent:
    """Return the line item another resource gets that is alike in every input."""
    return with_item(
        priced,
        {"address": address, "input_sources": dict(priced.item.input_sources)},
    )


def with_item(priced: PricedComponent, update: dict[str, object]) -> PricedComponent:
    """Return ``priced`` with fields of its line item replaced."""
    return PricedComponent(
        priced.item.model_copy(update=update),
        priced.provider,
        priced.service,
        priced.selector,
        priced.region,
        priced.tiers,
        priced.scalable,
        priced.no_allowance,
    )


def _again(kept: tuple[PricedComponent, bool], request: ComponentRequest) -> PricedComponent:
    """Return the line item another resource gets for the same component and values."""
    priced, region_assumed = kept
    sources = dict(request.sources)
    if region_assumed:
        sources["price_region"] = Source.ASSUMED
    return with_item(
        priced, {"address": request.address, "input_sources": sources, "flow": request.flow}
    )


def to_quantity(value: object) -> Decimal | None:
    """Return a CEL result as a non-negative finite ``Decimal``, or ``None`` when it is not one.

    A quantity read straight from the code can be a number written as text (``disk_size = "100"``).
    """
    if isinstance(value, str) and NUMBER_TEXT.fullmatch(value):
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
    component: CostComponent,
    request: ComponentRequest,
    prices: PriceSource,
    outcomes: Outcomes | None = None,
) -> PricedComponent | None:
    """Price one component.

    Args:
        component: The catalog component.
        request: Where and for what it is priced.
        prices: The price source.
        outcomes: Keeps the prices found for later components.

    Returns:
        The priced (or unpriced) component, or ``None`` when its ``when`` is false.
    """
    service = component.price.service
    find = outcomes.find if outcomes is not None else find_price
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
        filed_under = _filed_under(component, request)
        never_free = component.without_allowance
        paid = never_free is not None and (
            cached_expression(never_free).evaluate(request.activation) is True
        )
    except ExpressionError as exc:
        missing = _missing_key(exc)
        if missing is not None:
            return unpriced(UnpricedReason.UNKNOWN_INPUT, missing)
        return unpriced(UnpricedReason.EXPRESSION_FAILED, str(exc))
    if isinstance(filters, Unknown):
        return unpriced(UnpricedReason.UNKNOWN_INPUT, filters.reason_text(), quantity)
    if isinstance(filed_under, Unknown):
        return unpriced(UnpricedReason.REGION_UNKNOWN, filed_under.reason_text(), quantity)
    if isinstance(request.region, str) and (apart := _sold_apart(request.provider, request.region)):
        return unpriced(UnpricedReason.PRICE_NOT_FOUND, apart, quantity)
    region = filed_under or request.region
    if isinstance(region, Unknown):
        return unpriced(UnpricedReason.REGION_UNKNOWN, region.reason_text(), quantity)
    selector = component.price.model_copy(update={"filters": filters, "region": filed_under})
    query = PriceQuery(
        provider=request.provider,
        service=service,
        region=region,
        unit=selector.unit,
        filters=filters,
        term=selector.term,
    )
    found = find(prices, query, selector)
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
            component.bundle, selection.tiers[0], query, selector, request, prices, find
        )
        if isinstance(tiers, str):
            return unpriced(UnpricedReason.PRICE_NOT_FOUND, tiers, quantity)
        selection = selection.model_copy(update={"tiers": tiers})
    if request.provider == "gcp":
        hours = Decimal(str(request.activation.get("month_hours", 730)))
        in_unit = tiers_in_unit(selection.tiers, component.unit, hours)
        selection = selection.model_copy(update={"tiers": in_unit})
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
        no_allowance=paid,
    )


def _filed_under(component: CostComponent, request: ComponentRequest) -> str | Unknown | None:
    """Return the place the catalog files the price under; ``None`` is the resource's region."""
    template = component.price.region
    if template is None:
        return None
    place = render_value(template, request.activation)
    if isinstance(place, Unknown) or place == template:
        return place
    return region_code(request.provider, place)


def _sold_apart(provider: str, region: str) -> str | None:
    """Say why a region sold by another company has no price, or ``None`` for the others.

    Prices that hold everywhere (an address on Azure, a hosted zone) do not hold there either.
    """
    if not region.startswith(_CHINA.get(provider, " ")):
        return None
    return (
        f"{region} is run by a separate company in China, with prices in yuan in a list of its "
        "own that is not read; give the cost under services in the load definitions"
    )


def _bundle_tiers(
    bundle: Bundle,
    covered: PricePoint,
    query: PriceQuery,
    selector: PriceSelector,
    request: ComponentRequest,
    prices: PriceSource,
    find: Callable[[PriceSource, PriceQuery, PriceSelector], _Lookup],
) -> list[PricePoint] | str:
    """Return the volume tiers of a bundle price, or what could not be found for them."""
    filters = render_filters(bundle.beyond, request.activation)
    if isinstance(filters, Unknown):
        return filters.reason_text()
    beyond = find(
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
