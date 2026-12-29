"""Google Cloud's price units, turned into the unit a component counts in.

The Cloud Billing Catalog writes one kind of price in different units: memory of a function per
``GiBy.h`` in Iowa and per ``GiBy.s`` in Mumbai, storage of AlloyDB per ``GiBy.h`` and of Cloud
SQL per ``GiBy.mo``. A component counts in one unit everywhere, so its price is turned into that
unit after it is chosen. A unit without a size or a time that is known here is left as it is.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Final

from stackweight.pricing.source import PricePoint

__all__ = ["price_factor", "tiers_in_unit"]

_SIZES: Final = {
    "By": Decimal(1),
    "KiBy": Decimal(2) ** 10,
    "MiBy": Decimal(2) ** 20,
    "GiBy": Decimal(2) ** 30,
    "TiBy": Decimal(2) ** 40,
    "PiBy": Decimal(2) ** 50,
    "MBy": Decimal(10) ** 6,
    "GBy": Decimal(10) ** 9,
    "TBy": Decimal(10) ** 12,
}
_COUNTED_SIZES: Final = {
    "KiB": _SIZES["KiBy"],
    "MiB": _SIZES["MiBy"],
    "GiB": _SIZES["GiBy"],
    "TiB": _SIZES["TiBy"],
    "GB": _SIZES["GBy"],
    "TB": _SIZES["TBy"],
}
_HOURS: Final = {"s": Decimal(1) / 3600, "min": Decimal(1) / 60, "h": Decimal(1), "d": Decimal(24)}
_COUNTED_TIMES: Final = {"second": "s", "minute": "min", "hour": "h", "day": "d", "month": "mo"}


def price_factor(price_unit: str, unit: str, month_hours: Decimal) -> Decimal:
    """Return how many ``price_unit`` one ``unit`` is, or 1 when the two cannot be compared.

    Args:
        price_unit: The price list's unit, such as ``GiBy.h``.
        unit: The component's unit, such as ``GiB-second`` or ``vCPU-hour``.
        month_hours: The hours of the month the estimate is for.
    """
    listed_size, _, listed_time = price_unit.rpartition(".")
    if not listed_size and listed_time in _SIZES:
        listed_size, listed_time = listed_time, ""
    counted_size, _, counted_time = unit.rpartition("-")
    if not counted_size and counted_time in _COUNTED_SIZES:
        counted_size, counted_time = counted_time, ""
    factor = Decimal(1)
    if listed_size in _SIZES and counted_size in _COUNTED_SIZES:
        factor = _COUNTED_SIZES[counted_size] / _SIZES[listed_size]
    hours = {**_HOURS, "mo": month_hours}
    time = _COUNTED_TIMES.get(counted_time)
    if listed_time in hours and time is not None and listed_time != time:
        factor *= hours[time] / hours[listed_time]
    return factor


def tiers_in_unit(tiers: list[PricePoint], unit: str, month_hours: Decimal) -> list[PricePoint]:
    """Return ``tiers`` with prices and limits per ``unit`` instead of the price list's unit."""
    factor = price_factor(tiers[0].unit, unit, month_hours)
    if factor == 1:
        return tiers
    return [
        tier.model_copy(
            update={
                "usd_per_unit": tier.usd_per_unit * factor,
                "tier_start": tier.tier_start / factor,
                "tier_end": None if tier.tier_end is None else tier.tier_end / factor,
            }
        )
        for tier in tiers
    ]
