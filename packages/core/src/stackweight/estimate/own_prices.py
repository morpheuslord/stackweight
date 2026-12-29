"""Prices a person entered: for a charge without one, or in place of the one that was pulled.

A price list does not hold everything. What a person knows from a contract, a quote or a page is
an :class:`OwnPrice`: the resource type it is for, the charge of it or the whole resource, the
amount and where it comes from. It is part of the pricing settings
(:class:`~stackweight.estimate.adjustments.PricingAdjustments`) and not of the price list, so no
pull changes it.

An own price fills in what has no price. It takes the place of a pulled price only where the
person says so (``replaces``). Every line it prices is marked with it.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date
from decimal import Decimal
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from stackweight.estimate.components import PricedComponent
from stackweight.estimate.model import LineItem, OwnPriceUse, ResourceState, UnpricedReason
from stackweight.models.resource import Resource
from stackweight.pricing.money import NonNegativeAmount

__all__ = ["MONTH", "OWN_COMPONENT", "OwnPrice", "with_own_prices"]

OWN_COMPONENT: Final = "own_price"
"""The component id of the line for a whole resource."""
MONTH: Final = "month"
_HOUR: Final = "hour"
_USD: Final = "USD"
_FREE: Final = "free:"
"""How the reason of a resource starts that the catalog itself says is free."""


class OwnPrice(BaseModel):
    """A price a person entered.

    Attributes:
        type: The resource type it is for, such as ``azurerm_route_server``.
        component: The charge of that type, by the id its line shows; without it the price is
            for the whole resource.
        region: The region it holds in; everywhere when not given.
        amount: The price in ``currency``, for ``per`` units.
        unit: What it is paid for: the unit the charge's line shows, or ``hour`` or ``month``
            for a whole resource.
        per: How many units the amount is for, such as 1000000 for a price per million.
        currency: ISO 4217 code.
        usd_rate: Units of ``currency`` per US dollar, for any currency but US dollars.
        note: Where the price comes from.
        entered_by: Who entered it.
        entered_on: The day it was entered or last changed.
        replaces: Use it also where a price was pulled.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: str = Field(pattern=r"^[a-z][a-z0-9_]{1,119}$")
    component: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{0,79}$")
    region: str | None = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9-]{1,39}$")
    amount: NonNegativeAmount
    unit: str = Field(min_length=1, max_length=60)
    per: Decimal = Field(default=Decimal(1), gt=0, le=Decimal(10) ** 12)
    currency: str = Field(default=_USD, pattern=r"^[A-Z]{3}$")
    usd_rate: Decimal | None = Field(default=None, gt=0, le=Decimal(10) ** 9)
    note: str = Field(min_length=1, max_length=500)
    entered_by: str | None = Field(default=None, max_length=320)
    entered_on: date | None = None
    replaces: bool = False

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.currency != _USD and self.usd_rate is None:
            msg = f"a price in {self.currency} needs usd_rate: how many {self.currency} a dollar is"
            raise ValueError(msg)
        if self.component is None and self.unit not in (_HOUR, MONTH):
            msg = "the price of a whole resource is for an hour or a month"
            raise ValueError(msg)
        return self

    @property
    def usd_per_unit(self) -> Decimal:
        """The price of one unit in US dollars."""
        usd = self.amount if self.currency == _USD else self.amount / (self.usd_rate or 1)
        return usd / self.per

    @property
    def applies_to(self) -> tuple[str, str | None, str | None]:
        """What it is for; two prices for the same are a mistake."""
        return self.type, self.component, self.region

    def use(self, *, instead: bool) -> OwnPriceUse:
        """Return the mark for a line it prices; ``instead`` of a pulled price or not."""
        return OwnPriceUse(
            amount=self.amount,
            currency=self.currency,
            unit=self.unit,
            per=self.per,
            note=self.note,
            entered_by=self.entered_by,
            entered_on=self.entered_on,
            instead_of_pulled=instead,
        )


type Priced = tuple[ResourceState, str | None, list[PricedComponent]]
"""The state of a resource, the reason for it and its line items."""


def with_own_prices(
    resource: Resource,
    region: object,
    priced: Priced,
    own: Sequence[OwnPrice],
    month_hours: int,
) -> Priced:
    """Return ``priced`` with the own prices that are for this resource.

    A resource that is switched off, or whose cost another one carries, stays as it is.
    """
    mine = _for(resource.type, region, own)
    state, reason, components = priced
    elsewhere = state is ResourceState.FREE and not (reason or "").startswith(_FREE)
    if not mine or state is ResourceState.EXCLUDED or elsewhere:
        return priced
    out = [
        _with_price(pc, mine[pc.item.component_id], month_hours)
        if pc.item.component_id in mine
        else pc
        for pc in components
    ]
    whole = mine.get(None)
    # A free resource stays free unless its own price says otherwise.
    empty = state is ResourceState.UNPRICED and not any(pc.item.monthly_usd for pc in out)
    if whole is not None and (whole.replaces or empty):
        instead = any(pc.item.priced for pc in components)
        out = [_line(resource, whole, month_hours, instead=instead)]
    if not any(pc.item.own_price for pc in out):
        return priced
    missing = [pc.item.reason for pc in out if not pc.item.priced]
    if state is ResourceState.UNPRICED or state is ResourceState.FREE:
        state = ResourceState.PRICED
    return state, missing[0] if missing else None, out


def _for(type_: str, region: object, own: Iterable[OwnPrice]) -> dict[str | None, OwnPrice]:
    """Return the own prices for a type, by charge; one for the region wins over a general one."""
    out: dict[str | None, OwnPrice] = {}
    for price in own:
        if price.type != type_ or price.region not in (None, region):
            continue
        if price.region is not None or price.component not in out:
            out[price.component] = price
    return out


def _with_price(pc: PricedComponent, own: OwnPrice, month_hours: int) -> PricedComponent:
    item = pc.item
    if item.priced and not own.replaces:
        return pc
    quantity = item.quantity
    gap = quantity is None and (item.reason or "").startswith(UnpricedReason.NO_COST_MODEL.value)
    unit = own.unit if gap else item.unit
    if gap and own.unit in (_HOUR, MONTH):
        quantity = _amount_of_month(own.unit, month_hours)
    if quantity is None or own.unit != unit:
        return pc  # how much of it is used is not known, or the price is for something else
    update = {
        "quantity": quantity,
        "unit": unit,
        "unit_price_usd": own.usd_per_unit,
        "monthly_usd": quantity * own.usd_per_unit,
        "priced": True,
        "reason": None,
        "price_skus": [],
        "alternatives": [],
        "snapshot_id": None,
        "tier_pool": None,
        "own_price": own.use(instead=item.priced),
    }
    return PricedComponent(
        item.model_copy(update=update),
        pc.provider,
        pc.service,
        region=pc.region,
        scalable=pc.scalable,
        no_allowance=True,
    )


def _amount_of_month(unit: str, month_hours: int) -> Decimal:
    return Decimal(month_hours if unit == _HOUR else 1)


def _line(resource: Resource, own: OwnPrice, month_hours: int, *, instead: bool) -> PricedComponent:
    quantity = _amount_of_month(own.unit, month_hours)
    item = LineItem(
        address=resource.address,
        component_id=OWN_COMPONENT,
        category="fixed",
        quantity=quantity,
        unit=own.unit,
        unit_price_usd=own.usd_per_unit,
        monthly_usd=quantity * own.usd_per_unit,
        priced=True,
        own_price=own.use(instead=instead),
    )
    return PricedComponent(item, resource.provider, OWN_COMPONENT, no_allowance=True)
