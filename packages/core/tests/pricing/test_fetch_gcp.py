from decimal import Decimal

import httpx
import pytest
import respx

from stackweight.pricing.errors import FetchError
from stackweight.pricing.fetchers.base import PoliteHttp
from stackweight.pricing.fetchers.gcp import GcpCatalogFetcher

BASE = "https://cloudbilling.googleapis.com/v1"
SERVICES = f"{BASE}/services"
SKUS = f"{BASE}/services/FIX0-0000-0001/skus"
KEY = "fixture-key-not-real"


def fetcher(client, fake_time):
    http = PoliteHttp(client, sleep=fake_time.sleep, clock=fake_time.clock)
    return GcpCatalogFetcher(client, KEY, http=http)


def test_gcp_requires_api_key():
    with httpx.Client() as client:
        with pytest.raises(FetchError, match="API key"):
            GcpCatalogFetcher(client, "")
        with pytest.raises(FetchError, match="API key"):
            GcpCatalogFetcher(client, "   ")


@respx.mock
def test_gcp_pages_with_next_page_token(recorded, fake_time):
    respx.get(SERVICES).mock(
        return_value=httpx.Response(200, content=(recorded / "gcp/services.json").read_bytes())
    )
    page1 = httpx.Response(200, content=(recorded / "gcp/skus-page1.json").read_bytes())
    page2 = httpx.Response(200, content=(recorded / "gcp/skus-page2.json").read_bytes())
    skus = respx.get(SKUS).mock(
        side_effect=lambda req: page2 if req.url.params.get("pageToken") == "tok2" else page1
    )
    with httpx.Client() as client:
        rows = list(fetcher(client, fake_time).fetch({"Compute Engine"}, None))
    assert skus.call_count == 2
    first, second = (c.request.url.params for c in skus.calls)
    assert first["key"] == KEY
    assert first["currencyCode"] == "USD"
    assert "pageToken" not in first
    assert second["pageToken"] == "tok2"
    core = [r for r in rows if r.sku == "FIX1-0000-0001"]
    assert {r.region for r in core} == {"us-central1", "us-east1"}
    assert core[0].usd_per_unit == Decimal("0.031611")
    assert core[0].unit == "h"
    assert core[0].service == "Compute Engine"
    assert core[0].attributes["resourceGroup"] == "CPU"
    spot = [r for r in rows if r.sku == "FIX1-0000-0002"]
    assert spot
    assert {(r.term, r.attributes["usageType"]) for r in spot} == {("on_demand", "Preemptible")}
    egress = sorted((r for r in rows if r.sku == "FIX1-0000-0003"), key=lambda r: r.tier_start)
    assert [(r.tier_start, r.usd_per_unit) for r in egress] == [
        (0, 0),
        (1, Decimal("0.12")),
        (1024, Decimal("0.11")),
    ]


@respx.mock
def test_gcp_region_filter_and_service_id(recorded, fake_time):
    respx.get(SERVICES).mock(
        return_value=httpx.Response(200, content=(recorded / "gcp/services.json").read_bytes())
    )
    respx.get(SKUS).mock(
        return_value=httpx.Response(200, content=(recorded / "gcp/skus-page2.json").read_bytes())
    )
    with httpx.Client() as client:
        rows = list(fetcher(client, fake_time).fetch({"FIX0-0000-0001"}, {"us-east1"}))
    assert rows == []


@respx.mock
def test_gcp_unknown_service(recorded, fake_time):
    respx.get(SERVICES).mock(
        side_effect=[
            httpx.Response(200, json={"services": [], "nextPageToken": "p2"}),
            httpx.Response(200, content=(recorded / "gcp/services.json").read_bytes()),
        ]
    )
    with httpx.Client() as client, pytest.raises(FetchError, match="Nope"):
        list(fetcher(client, fake_time).fetch({"Nope"}, None))


@respx.mock
def test_gcp_unknown_service_is_named_and_the_others_are_read(recorded, fake_time):
    respx.get(SERVICES).mock(
        return_value=httpx.Response(200, content=(recorded / "gcp/services.json").read_bytes())
    )
    respx.get(SKUS).mock(
        return_value=httpx.Response(200, content=(recorded / "gcp/skus-page2.json").read_bytes())
    )
    with httpx.Client() as client:
        prices = fetcher(client, fake_time)
        rows = list(prices.fetch({"Compute Engine", "Nope"}, None))
    assert rows
    assert {r.service for r in rows} == {"Compute Engine"}
    assert prices.problems == ["GCP services not found in the billing catalog: Nope"]


@respx.mock
def test_gcp_error_hides_key_and_gives_resume_point(recorded, fake_time):
    respx.get(SERVICES).mock(
        return_value=httpx.Response(200, content=(recorded / "gcp/services.json").read_bytes())
    )
    respx.get(SKUS).mock(return_value=httpx.Response(403))
    with httpx.Client() as client, pytest.raises(FetchError) as info:
        list(fetcher(client, fake_time).fetch({"Compute Engine"}, None))
    assert KEY not in str(info.value)
    assert info.value.resume_from == "FIX0-0000-0001:"


@respx.mock
def test_gcp_detects_token_loop(fake_time):
    respx.get(SKUS).mock(return_value=httpx.Response(200, json={"skus": [], "nextPageToken": "a"}))
    with httpx.Client() as client, pytest.raises(FetchError, match="already returned"):
        list(fetcher(client, fake_time).resume("FIX0-0000-0001", "Compute Engine", None))


@respx.mock
@pytest.mark.parametrize(
    ("skus", "match"),
    [
        ({"skus": "x"}, "no skus list"),
        (
            {
                "skus": [
                    {
                        "skuId": "s",
                        "category": {"usageType": "OnDemand"},
                        "pricingInfo": [{"effectiveTime": "2026-01-01"}],
                    }
                ]
            },
            "cannot be read",
        ),
        (
            {
                "skus": [
                    {
                        "skuId": "s",
                        "category": {"usageType": "OnDemand"},
                        "serviceRegions": ["r"],
                        "pricingInfo": [
                            {
                                "effectiveTime": "2026-01-01",
                                "pricingExpression": {
                                    "usageUnit": "h",
                                    "tieredRates": [
                                        {"unitPrice": {"currencyCode": "EUR", "units": "1"}}
                                    ],
                                },
                            }
                        ],
                    }
                ]
            },
            "cannot be read",
        ),
    ],
)
def test_gcp_bad_pages(fake_time, skus, match):
    respx.get(SKUS).mock(return_value=httpx.Response(200, json=skus))
    with httpx.Client() as client, pytest.raises(FetchError, match=match):
        list(fetcher(client, fake_time).resume("FIX0-0000-0001", "Compute Engine", None))


@respx.mock
def test_gcp_sku_without_pricing_skipped(fake_time):
    page = {"skus": [{"skuId": "s", "category": {"usageType": "OnDemand"}, "pricingInfo": []}]}
    respx.get(SKUS).mock(return_value=httpx.Response(200, json=page))
    with httpx.Client() as client:
        assert (
            list(fetcher(client, fake_time).resume("FIX0-0000-0001", "Compute Engine", None)) == []
        )


@respx.mock
def test_gcp_prices_that_hold_everywhere_are_always_read(fake_time):
    def sku(name: str, region: str) -> dict[str, object]:
        rate = {"startUsageAmount": 0, "unitPrice": {"currencyCode": "USD", "nanos": 45000000}}
        return {
            "skuId": name,
            "category": {"usageType": "OnDemand"},
            "serviceRegions": [region],
            "pricingInfo": [
                {
                    "effectiveTime": "2026-01-01",
                    "pricingExpression": {"usageUnit": "h", "tieredRates": [rate]},
                }
            ],
        }

    places = {"everywhere": "global", "here": "us-east1", "wide": "asia", "there": "asia-east1"}
    page = {"skus": [sku(name, region) for name, region in places.items()]}
    respx.get(SKUS).mock(return_value=httpx.Response(200, json=page))
    with httpx.Client() as client:
        rows = list(
            fetcher(client, fake_time).resume("FIX0-0000-0001", "Compute Engine", {"us-east1"})
        )
    assert [r.sku for r in rows] == ["everywhere", "here", "wide"]
