from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
import respx

from stackweight.pricing.errors import FetchError
from stackweight.pricing.fetchers.azure import AzureRetailFetcher, odata_string
from stackweight.pricing.fetchers.base import PoliteHttp

URL = "https://prices.azure.com/api/retail/prices"


def fetcher(client, fake_time, **kw):
    http = PoliteHttp(
        client, rate_limit_per_s=5, sleep=fake_time.sleep, clock=fake_time.clock, **kw
    )
    return AzureRetailFetcher(client, http=http)


def pages(recorded):
    first = httpx.Response(200, content=(recorded / "azure/page1.json").read_bytes())
    second = httpx.Response(200, content=(recorded / "azure/page2.json").read_bytes())

    def answer(request: httpx.Request) -> httpx.Response:
        return second if request.url.params.get("$skip") == "100" else first

    return answer


@respx.mock
def test_azure_follows_next_page_link(recorded, fake_time):
    route = respx.get(URL).mock(side_effect=pages(recorded))
    with httpx.Client() as client:
        rows = list(fetcher(client, fake_time).fetch({"Virtual Machines"}, {"eastus"}))
    # one paged request for the region, one for the prices that belong to no region
    assert route.call_count == 4
    placeless = route.calls[2].request.url.params["$filter"]
    assert "armRegionName eq ''" in placeless
    assert "armRegionName eq 'Zone 1'" in placeless
    first_request = route.calls[0].request
    assert first_request.url.params["api-version"] == "2023-01-01-preview"
    assert first_request.url.params["$filter"] == (
        "serviceName eq 'Virtual Machines' and armRegionName eq 'eastus'"
    )
    by_term = {(r.term, r.sku) for r in rows}
    meter = "00000000-0000-0000-0000-000000000001"
    assert by_term >= {
        ("on_demand", meter),
        ("reserved", f"{meter}/1 Year"),
        ("savings_plan", f"{meter}/SavingsPlan/1 Year"),
        ("savings_plan", f"{meter}/SavingsPlan/3 Years"),
    }
    # DevTestConsumption is skipped
    assert all("Dev" not in r.attributes.get("meterName", "") for r in rows)
    vm = next(r for r in rows if r.sku == meter)
    assert vm.usd_per_unit == Decimal("0.123456")
    assert vm.unit == "1 Hour"
    assert vm.region == "eastus"
    assert vm.attributes["armSkuName"] == "Standard_X9_fictional"
    assert vm.attributes["isPrimaryMeterRegion"] == "true"
    egress = sorted((r for r in rows if r.sku.endswith("0005")), key=lambda r: r.tier_start)
    assert sorted({(r.tier_start, r.usd_per_unit) for r in egress}) == [
        (0, 0),
        (100, Decimal("0.087")),
    ]
    # paced at no more than five requests a second
    assert fake_time.sleeps == [pytest.approx(0.2)] * 3


@respx.mock
def test_azure_retries_429_with_backoff(recorded, fake_time):
    ok = httpx.Response(200, content=(recorded / "azure/page2.json").read_bytes())
    route = respx.get(URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(429),
            httpx.Response(503),
            ok,
        ]
    )
    with httpx.Client() as client:
        rows = list(fetcher(client, fake_time, backoff_s=1.0).fetch({"Virtual Machines"}, None))
    assert route.call_count == 4
    assert len(rows) == 2
    assert route.calls[0].request.url.params["$filter"] == "serviceName eq 'Virtual Machines'"
    # Long pauses while there are too many requests, a short one for an error of the server.
    assert fake_time.sleeps == [15.0, 30.0, 1.0]


@respx.mock
def test_azure_gives_up_after_retries_with_resume_point(fake_time):
    respx.get(URL).mock(return_value=httpx.Response(429))
    with httpx.Client() as client, pytest.raises(FetchError, match="429") as info:
        list(fetcher(client, fake_time, max_pauses=2).fetch({"Storage"}, {"westeurope"}))
    assert info.value.resume_from is not None
    assert info.value.resume_from.startswith(URL)


@respx.mock
def test_azure_resume_from_page(recorded, fake_time):
    route = respx.get(URL).mock(side_effect=pages(recorded))
    resume = URL + "?$skip=100"
    with httpx.Client() as client:
        rows = list(fetcher(client, fake_time).resume(resume, "Virtual Machines"))
    assert route.call_count == 1
    assert len(rows) == 2


@respx.mock
def test_azure_refuses_paging_off_host(fake_time):
    page = {"Items": [], "NextPageLink": "https://evil.example/api/retail/prices?$skip=100"}
    respx.get(URL).mock(return_value=httpx.Response(200, json=page))
    with httpx.Client() as client, pytest.raises(FetchError, match="refusing"):
        list(fetcher(client, fake_time).fetch({"Storage"}, None))


@respx.mock
def test_azure_detects_paging_loop(fake_time):
    page = {"Items": [], "NextPageLink": URL + "?$skip=1"}
    respx.get(URL).mock(return_value=httpx.Response(200, json=page))
    with httpx.Client() as client, pytest.raises(FetchError, match="already returned"):
        list(fetcher(client, fake_time).fetch({"Storage"}, None))


@respx.mock
@pytest.mark.parametrize(
    ("body", "match"),
    [
        (b"[1]", "not a JSON object"),
        (b"{bad", "not valid JSON"),
        (b'{"Items": 3}', "no Items"),
        (
            b'{"Items": [{"currencyCode": "USD", "type": "Consumption", "retailPrice": "x",'
            b' "effectiveStartDate": "2026-01-01", "meterId": "m"}]}',
            "cannot be read",
        ),
    ],
)
def test_azure_bad_pages(fake_time, body, match):
    respx.get(URL).mock(return_value=httpx.Response(200, content=body))
    with httpx.Client() as client, pytest.raises(FetchError, match=match):
        list(fetcher(client, fake_time).fetch({"Storage"}, None))


@respx.mock
def test_azure_skips_other_currencies(fake_time):
    item = {"currencyCode": "EUR", "type": "Consumption", "retailPrice": 1, "meterId": "m"}
    respx.get(URL).mock(return_value=httpx.Response(200, json={"Items": [item]}))
    with httpx.Client() as client:
        assert list(fetcher(client, fake_time).fetch({"Storage"}, None)) == []


def _spot(price: float, start: str, end: str | None = None) -> dict[str, object]:
    dates = {"effectiveStartDate": start, **({"effectiveEndDate": end} if end else {})}
    return {
        "currencyCode": "USD",
        "type": "Consumption",
        "retailPrice": price,
        "unitOfMeasure": "1 Hour",
        "armRegionName": "eastus",
        "meterId": "spot",
        **dates,
    }


@respx.mock
@pytest.mark.parametrize(
    ("now", "price"),
    [
        (datetime(2026, 12, 31, 23, 58, tzinfo=UTC), "0.019277"),
        (datetime(2027, 1, 1, tzinfo=UTC), "0.017741"),
    ],
)
def test_azure_takes_the_price_that_holds_now(fake_time, now, price):
    """A price that changed stands twice in the list, the old one with its end."""
    items = [
        _spot(0.019277, "2026-12-01T00:00:00Z", "2026-12-31T23:59:00Z"),
        _spot(0.017741, "2027-01-01T00:00:00Z"),
    ]
    respx.get(URL).mock(return_value=httpx.Response(200, json={"Items": items}))
    with httpx.Client() as client:
        http = PoliteHttp(client, sleep=fake_time.sleep, clock=fake_time.clock)
        source = AzureRetailFetcher(client, http=http, now=lambda: now)
        rows = list(source.fetch({"Virtual Machines"}, None))
    assert [row.usd_per_unit for row in rows] == [Decimal(price)]


def test_odata_quotes_are_doubled():
    assert odata_string("it's") == "'it''s'"


def test_default_construction_uses_rate_limit():
    with httpx.Client() as client:
        assert AzureRetailFetcher(client, rate_limit_per_s=2).provider == "azure"
