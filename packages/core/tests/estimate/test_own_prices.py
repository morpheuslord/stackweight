"""Prices a person entered."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError
from support.estimating import (
    MemoryPrices,
    SimpleGraph,
    component,
    cost_model,
    make_catalog,
    resource,
)

from stackweight.cli.estimate_table import render_table
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.files import load_adjustments
from stackweight.estimate.model import Estimate, LineItem, ResourceState
from stackweight.estimate.own_prices import OwnPrice

MODEL = cost_model(
    "aws_instance",
    component("hours", "730", filters={"instanceType": "${attrs.instance_type}"}, unit="Hrs"),
)
CATALOG = make_catalog([MODEL], free=["aws_iam_role"])
STACK = SimpleGraph(
    [
        resource("aws_instance.a", attrs={"instance_type": "new.large"}),
        resource("aws_mystery.m"),
        resource("aws_iam_role.r"),
    ]
)


def _own(**given: object) -> OwnPrice:
    return OwnPrice.model_validate(
        {"type": "aws_instance", "amount": "0.5", "unit": "hour", "note": "the quote", **given}
    )


def _estimate(*own: OwnPrice, prices: MemoryPrices | None = None, **more: object) -> Estimate:
    adjustments = PricingAdjustments.model_validate({"own_prices": list(own), **more})
    return EstimateEngine(CATALOG, prices or MemoryPrices()).estimate(STACK, {}, adjustments)


def _line(estimate: Estimate, address: str) -> LineItem:
    (line,) = [i for i in estimate.line_items if i.address == address]
    return line


def test_a_charge_without_a_price_takes_the_one_entered() -> None:
    unit = _line(_estimate(), "aws_instance.a").unit
    found = _estimate(_own(component="hours", unit=unit, entered_by="Ana"))
    line = _line(found, "aws_instance.a")
    assert (line.priced, line.monthly_usd, line.reason) == (True, Decimal(365), None)
    assert line.own_price is not None
    assert (line.own_price.note, line.own_price.entered_by) == ("the quote", "Ana")
    assert not line.own_price.instead_of_pulled
    assert found.resource_states["aws_instance.a"] is ResourceState.PRICED


def test_a_price_for_another_unit_is_not_used() -> None:
    line = _line(_estimate(_own(component="hours", unit="GB")), "aws_instance.a")
    assert not line.priced


def test_a_type_nobody_prices_takes_a_price_for_the_whole_resource() -> None:
    found = _estimate(
        _own(
            type="aws_mystery", amount="90", unit="month", per="2", currency="EUR", usd_rate="0.9"
        ),
        month_hours=100,
    )
    line = _line(found, "aws_mystery.m")
    assert (line.component_id, line.monthly_usd) == ("own_price", Decimal(50))
    by_hour = _estimate(_own(type="aws_mystery"), month_hours=100)
    assert _line(by_hour, "aws_mystery.m").monthly_usd == Decimal(50)


def test_a_pulled_price_stays_unless_the_person_says_otherwise() -> None:
    known = SimpleGraph([resource("aws_instance.a", attrs={"instance_type": "t3.large"})])
    prices = MemoryPrices().add("SKU", "0.1", instanceType="t3.large")
    engine = EstimateEngine(CATALOG, prices)
    pulled = engine.estimate(known, {}, PricingAdjustments()).line_items[0]
    assert pulled.monthly_usd == Decimal(73)
    for replaces in (False, True):
        own = _own(component="hours", unit=pulled.unit, replaces=replaces)
        line = engine.estimate(known, {}, PricingAdjustments(own_prices=[own])).line_items[0]
        assert (line.own_price is not None) is replaces
        assert line.monthly_usd == (Decimal(365) if replaces else pulled.monthly_usd)
        assert replaces is False or (line.own_price and line.own_price.instead_of_pulled)


def test_a_free_resource_stays_free_unless_the_price_replaces() -> None:
    assert _estimate(_own(type="aws_iam_role")).resource_states["aws_iam_role.r"] == "free"
    found = _estimate(_own(type="aws_iam_role", replaces=True))
    assert _line(found, "aws_iam_role.r").monthly_usd == Decimal(365)


def test_a_price_for_the_region_wins_and_another_region_has_none() -> None:
    general, here = _own(type="aws_mystery"), _own(type="aws_mystery", amount="1")
    region = STACK.region_of("aws_mystery.m")
    assert isinstance(region, str)
    found = _estimate(here.model_copy(update={"region": region}), general)
    assert _line(found, "aws_mystery.m").monthly_usd == Decimal(730)
    away = _estimate(here.model_copy(update={"region": "xx-far-1"}))
    assert away.resource_states["aws_mystery.m"] is ResourceState.UNPRICED


def test_no_discount_comes_off_a_price_that_was_entered() -> None:
    found = _estimate(_own(type="aws_mystery"), discount_pct={"aws": "10"})
    assert found.totals.total_usd == Decimal(365)


@pytest.mark.parametrize(
    ("given", "says"),
    [
        ({"currency": "EUR"}, "needs usd_rate"),
        ({"unit": "GB"}, "for an hour or a month"),
        ({"note": ""}, "at least 1 character"),
        ({"amount": "-1"}, "must not be negative"),
    ],
)
def test_a_price_that_cannot_be_used_is_refused(given: dict[str, object], says: str) -> None:
    with pytest.raises(ValidationError, match=says):
        _own(**given)


def test_two_prices_for_the_same_charge_are_refused() -> None:
    with pytest.raises(ValidationError, match="more than one own price for aws_instance hours"):
        PricingAdjustments(own_prices=[_own(component="hours"), _own(component="hours")])


def test_an_adjustments_file_holds_them() -> None:
    text = """
own_prices:
  - {type: azurerm_route_server, amount: 0.45, unit: hour, note: The Route Server page}
"""
    (own,) = load_adjustments(text).own_prices
    assert (own.usd_per_unit, own.component) == (Decimal("0.45"), None)


def test_the_table_says_whose_price_it_is() -> None:
    own = _own(type="aws_mystery", per="2", entered_by="Ana", replaces=True)
    text = render_table(_estimate(own))
    assert "Your own prices:\n  aws_mystery.m own_price: 0.5 USD per 2 hour" in text
    assert "(the quote, entered by Ana)" in text
