"""Prices filed under a region, and those a provider files under ``global``."""

from decimal import Decimal

import pytest

from stackweight.pricing.lookup import find_price
from stackweight.pricing.selector import PriceSelector
from stackweight.pricing.source import PricePoint, PriceQuery


class Prices:
    """A price source holding one price per (region, description)."""

    def __init__(self, *rows: tuple[str, str]) -> None:
        self.rows = rows

    def find(self, query: PriceQuery) -> list[PricePoint]:
        return [
            PricePoint(
                sku=f"{region}:{name}",
                usd_per_unit=Decimal(1),
                unit="h",
                attributes={"description": name},
                snapshot_id="s",
            )
            for region, name in self.rows
            if region == query.region
        ]


def lookup(prices: Prices, provider: str, region: str | None = None) -> tuple[str, str] | None:
    selector = PriceSelector(service="S", filters={"description": "NAT"}, region=region)
    query = PriceQuery(
        provider=provider,
        service="S",
        region=region or "us-east1",
        unit=None,
        filters=selector.filters,
        term=selector.term,
    )
    found = find_price(prices, query, selector)  # type: ignore[arg-type]
    return None if found is None else (found[0].tiers[0].sku, found[1])


def test_the_resources_region_comes_first() -> None:
    prices = Prices(("us-east1", "NAT"), ("global", "NAT"))
    assert lookup(prices, "gcp") == ("us-east1:NAT", "us-east1")


def test_a_google_price_that_holds_everywhere_is_found() -> None:
    assert lookup(Prices(("global", "NAT")), "gcp") == ("global:NAT", "global")
    assert lookup(Prices(("global", "Other")), "gcp") is None


@pytest.mark.parametrize(("provider", "region"), [("aws", None), ("gcp", "us-west1")])
def test_no_other_list_and_no_named_region_falls_back(provider: str, region: str | None) -> None:
    assert lookup(Prices(("global", "NAT")), provider, region) is None


def test_load_balancers_are_looked_up_in_both_price_lists() -> None:
    """The newer AWS regions file them under AWSELB only."""

    class Lists:
        def find(self, query: PriceQuery) -> list[PricePoint]:
            family = query.filters["productFamily"]
            if query.service != "AWSELB":
                return []
            return [
                PricePoint(
                    sku="elb",
                    usd_per_unit=Decimal(1),
                    unit="Hrs",
                    attributes={"productFamily": family},
                    snapshot_id="s",
                )
            ]

    def look(family: str) -> bool:
        selector = PriceSelector(service="AmazonEC2", filters={"productFamily": family})
        query = PriceQuery(
            provider="aws",
            service="AmazonEC2",
            region="me-central-1",
            unit=None,
            filters=selector.filters,
            term=selector.term,
        )
        return find_price(Lists(), query, selector) is not None  # type: ignore[arg-type]

    assert look("Load Balancer-Application")
    assert not look("NAT Gateway")
