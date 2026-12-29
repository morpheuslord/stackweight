"""Google Cloud lists one kind of price in different units; a component counts in one."""

from __future__ import annotations

from decimal import Decimal

import pytest

from stackweight.pricing.source import PricePoint
from stackweight.pricing.units import price_factor, tiers_in_unit


@pytest.mark.parametrize(
    ("price_unit", "unit", "factor"),
    [
        ("GiBy.h", "GiB-second", Decimal(1) / 3600),
        ("GiBy.s", "GiB-second", 1),
        ("GiBy.h", "GiB-month", 730),
        ("GiBy.mo", "GiB-month", 1),
        ("d", "CA-month", Decimal(730) / 24),
        ("h", "vCPU-hour", 1),
        ("GBy", "GiB", Decimal(2) ** 30 / Decimal(10) ** 9),
        ("GBy.h", "GiB-hour", Decimal(2) ** 30 / Decimal(10) ** 9),
        ("GiBy", "TiB", 1024),
        ("mo", "version-month", 1),
        ("count", "job-day", 1),
        ("mo", "IOPS-month", 1),
    ],
)
def test_price_factor(price_unit: str, unit: str, factor: Decimal | int) -> None:
    assert price_factor(price_unit, unit, Decimal(730)) == factor


def test_the_limits_of_the_tiers_move_with_the_price() -> None:
    price = PricePoint(
        sku="s", unit="GiBy", usd_per_unit=Decimal(0), attributes={}, snapshot_id="test"
    )
    tiers = [
        price.model_copy(update={"tier_end": Decimal(1024)}),
        price.model_copy(update={"usd_per_unit": Decimal("0.5"), "tier_start": Decimal(1024)}),
    ]
    first, second = tiers_in_unit(tiers, "TiB", Decimal(730))
    assert (first.tier_end, second.tier_start) == (1, 1)
    assert second.usd_per_unit == 512
