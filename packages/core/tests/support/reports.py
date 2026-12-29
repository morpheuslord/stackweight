"""Reports and price rows for the tests of ``stackweight.reports``. No prices of a real list."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from typing import Final

from stackweight.pricing.fetchers.base import PriceRow
from stackweight.reports.forms import BILL, PER_UNIT, PRICE, UNIT_PRICE_WRONG, US_DOLLARS, written
from stackweight.reports.official import ReadRows

ALARM: Final = {
    "problem": UNIT_PRICE_WRONG,
    "cloud": "AWS",
    "type": "aws_cloudwatch_metric_alarm",
    "region": "eu-west-1",
    "per": PER_UNIT,
    "stackweight": "0.10 per alarm",
    "provider": "$0.30",
    "currency": US_DOLLARS,
    "page": "https://aws.amazon.com/cloudwatch/pricing/",
    "read": "2026-12-29",
    "version": "1.0.2",
}
"""A report of an alarm's price."""


def price_report(**answers: str) -> dict[str, str]:
    """Return the answers of a report, with some of them changed."""
    return dict.fromkeys(PRICE, "") | ALARM | answers


def bill_report(**answers: str) -> dict[str, str]:
    """Return the answers of a comparison with a bill."""
    good = {
        "clouds": "AWS",
        "month": "2026-11",
        "size": "Up to 10 resources",
        "costs": "AmazonEC2, 412.50, 431.10\nAmazonRDS, 198.00, 197.62",
        "currency": US_DOLLARS,
    }
    return dict.fromkeys(BILL, "") | good | answers


def body_of(answers: dict[str, str]) -> str:
    """Return a report as GitHub writes it."""
    return written(answers, PRICE)


def row(sku: str, price: str, usage: str, unit: str = "Alarms", **attributes: str) -> PriceRow:
    """Return a row of CloudWatch's list in Ireland."""
    return PriceRow(
        provider="aws",
        service="AmazonCloudWatch",
        sku=sku,
        region="eu-west-1",
        unit=unit,
        usd_per_unit=Decimal(price),
        term="on_demand",
        effective_from=date(2026, 12, 1),
        attributes={"usagetype": usage, "productFamily": "Alarm", **attributes},
    )


def alarm_rows() -> list[PriceRow]:
    """Return the rows for both kinds of alarm."""
    return [
        row("STANDARD", "0.10", "EU-CW:AlarmMonitorUsage", alarmType="Standard"),
        row("HIGH", "0.30", "EU-CW:HighResAlarmMonitorUsage", alarmType="High Resolution"),
    ]


def reader(rows: Iterable[PriceRow], asked: list[set[str]] | None = None) -> ReadRows:
    """Return a reader of ``rows`` that notes which services were asked for."""
    listed = list(rows)

    def read(provider: str, services: set[str], _regions: set[str] | None) -> list[PriceRow]:
        if asked is not None:
            asked.append(services)
        return [r for r in listed if r.provider == provider and r.service in services]

    return read
