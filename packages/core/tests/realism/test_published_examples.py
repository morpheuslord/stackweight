"""Stacks priced the way the providers' own pages price them.

Every case cites its page and the day it was read. A case that fails means the engine or a cost
model puts a bill together differently from the provider: fix that, not the case.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from support.realism import Case, dollars, estimate, read_cases

CASES = [case for name in ("aws", "aws_more", "azure", "gcp") for case in read_cases(name)]


def _close(actual: Decimal, wanted: Decimal, within_percent: Decimal) -> bool:
    # Pages print whole cents: half a cent off is the same figure.
    return abs(actual - wanted) <= max(abs(wanted) * within_percent / 100, Decimal("0.0051"))


def test_there_are_enough_cases_and_each_is_named_once() -> None:
    names = [case.id for case in CASES]
    assert len(names) == len(set(names))
    assert len(names) >= 60
    for provider in ("aws", "azurerm", "google"):
        assert any(address.startswith(provider) for case in CASES for address in case.stack)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
def test_the_estimate_matches_the_page(case: Case) -> None:
    est = estimate(
        case.stack,
        case.usage,
        region=case.region,
        page_prices=case.page_prices,
        **case.adjustments,
    )
    items = est.line_items
    table = "\n".join(f"{i.component_id}: {i.quantity} x {i.unit_price_usd}" for i in items)
    expect = case.expect
    unpriced = [
        f"{i.address} {i.component_id}: {i.reason}"
        for i in items
        if not i.priced and (not expect.only or i.component_id in expect.only)
    ]
    assert not unpriced
    assert expect.total is not None or expect.lines or expect.quantities
    within = expect.within_percent
    if expect.total is not None:
        total = dollars(items, expect.only)
        assert _close(total, expect.total, within), f"{total} is not {expect.total}\n{table}"
    for component, wanted in expect.lines.items():
        cost = dollars(items, [component])
        assert _close(cost, wanted, within), f"{component}: {cost} is not {wanted}\n{table}"
    for component, wanted in expect.quantities.items():
        quantity = sum(
            (i.quantity or Decimal(0) for i in items if i.component_id == component), Decimal(0)
        )
        assert _close(quantity, wanted, within), f"{component}: {quantity} is not {wanted}\n{table}"
