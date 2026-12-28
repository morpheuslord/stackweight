import httpx
import pytest
import respx

from stackweight.pricing.errors import FetchError
from stackweight.pricing.fetchers.base import (
    PoliteHttp,
    PriceRow,
    build_client,
    require_same_origin,
)
from stackweight.version import __version__

URL = "https://api.example.test/x"


@respx.mock
def test_transport_errors_retry_then_fail(fake_time):
    route = respx.get(URL).mock(side_effect=httpx.ConnectError("down"))
    with httpx.Client() as client:
        http = PoliteHttp(client, max_retries=2, sleep=fake_time.sleep, clock=fake_time.clock)
        with pytest.raises(FetchError, match="ConnectError"):
            http.get(URL + "?key=secret")
    assert route.call_count == 3
    assert fake_time.sleeps == [1.0, 2.0]


@respx.mock
def test_transport_error_then_success(fake_time):
    respx.get(URL).mock(side_effect=[httpx.ReadTimeout("slow"), httpx.Response(200, json={})])
    with httpx.Client() as client:
        http = PoliteHttp(client, sleep=fake_time.sleep, clock=fake_time.clock)
        assert http.get(URL).status_code == 200


@respx.mock
@pytest.mark.parametrize(
    ("header", "expected"), [("abc", 15.0), ("9999", 15.0), ("0", 15.0), ("40", 40.0)]
)
def test_retry_after_ignored_when_unusable(fake_time, header, expected):
    respx.get(URL).mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": header}), httpx.Response(200)]
    )
    with httpx.Client() as client:
        PoliteHttp(client, sleep=fake_time.sleep, clock=fake_time.clock).get(URL)
    assert fake_time.sleeps == [expected]


@respx.mock
def test_error_message_hides_query(fake_time):
    respx.get(URL).mock(return_value=httpx.Response(404))
    with httpx.Client() as client, pytest.raises(FetchError) as info:
        PoliteHttp(client, sleep=fake_time.sleep, clock=fake_time.clock).get(
            URL, params={"key": "secret"}
        )
    assert "secret" not in str(info.value)
    assert "404" in str(info.value)


def test_rate_limit_must_be_positive():
    with httpx.Client() as client, pytest.raises(ValueError, match="positive"):
        PoliteHttp(client, rate_limit_per_s=0)


@pytest.mark.parametrize("url", ["http://api.example.test/x", "https://other.test/x"])
def test_require_same_origin_refuses(url):
    with pytest.raises(FetchError):
        require_same_origin(url, "https://api.example.test/x")


def test_price_row_tier_order():
    with pytest.raises(ValueError, match="tier_end"):
        PriceRow(
            provider="aws",
            service="s",
            sku="k",
            region="r",
            unit="u",
            usd_per_unit=1,
            tier_start=5,
            tier_end=1,
            term="on_demand",
            attributes={},
            effective_from="2026-01-01",
        )


@respx.mock
def test_build_client_sends_plain_user_agent():
    route = respx.get(URL).mock(return_value=httpx.Response(200))
    with build_client() as client:
        client.get(URL)
    agent = route.calls[0].request.headers["User-Agent"]
    assert agent == f"stackweight/{__version__}"


def test_build_client_refuses_plain_http():
    with build_client() as client, pytest.raises(FetchError, match="HTTPS"):
        client.get("http://api.example.test/x")


@respx.mock
def test_build_client_does_not_follow_redirects(fake_time):
    respx.get(URL).mock(
        return_value=httpx.Response(302, headers={"Location": "https://elsewhere.test/"})
    )
    with build_client() as client, pytest.raises(FetchError, match="302"):
        PoliteHttp(client, sleep=fake_time.sleep, clock=fake_time.clock).get(URL)


def test_build_client_has_bounded_timeouts():
    with build_client() as client:
        timeout = client.timeout
    assert timeout.connect is not None
    assert timeout.read is not None


@pytest.mark.parametrize("url", ["http://api.example.test/x", "ftp://api.example.test/x", "x"])
def test_polite_http_refuses_non_https(fake_time, url):
    with httpx.Client() as client, pytest.raises(FetchError, match="HTTPS"):
        PoliteHttp(client, sleep=fake_time.sleep, clock=fake_time.clock).get(url)


@respx.mock
def test_body_over_limit_raises(fake_time):
    respx.get(URL).mock(return_value=httpx.Response(200, content=b"x" * 2048))
    with httpx.Client() as client, pytest.raises(FetchError, match="more than 1024 bytes"):
        PoliteHttp(client, max_bytes=1024, sleep=fake_time.sleep, clock=fake_time.clock).get(URL)


@respx.mock
def test_declared_length_over_limit_raises_before_reading(fake_time):
    respx.get(URL).mock(
        return_value=httpx.Response(200, headers={"Content-Length": "99999"}, content=b"{}")
    )
    with httpx.Client() as client, pytest.raises(FetchError, match="more than"):
        PoliteHttp(client, max_bytes=1024, sleep=fake_time.sleep, clock=fake_time.clock).get(URL)


@respx.mock
def test_gzip_body_is_decoded_once(fake_time):
    import gzip as _gzip

    body = _gzip.compress(b'{"a": 1}')
    respx.get(URL).mock(
        return_value=httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=body)
    )
    with httpx.Client() as client:
        response = PoliteHttp(client, sleep=fake_time.sleep, clock=fake_time.clock).get(URL)
    assert response.json() == {"a": 1}


@respx.mock
def test_too_many_requests_wait_for_minutes_and_slow_down(fake_time):
    """Azure's price site asked for a pause that was longer than half a minute."""
    asks = 6
    respx.get(URL).mock(side_effect=[*[httpx.Response(429)] * asks, *[httpx.Response(200)] * 3])
    told: list[str] = []
    with httpx.Client() as client:
        http = PoliteHttp(
            client, sleep=fake_time.sleep, clock=fake_time.clock, on_pause=told.append
        )
        http.get(URL)
        assert fake_time.sleeps == [15, 30, 60, 120, 240, 300]
        assert told[0] == (
            "api.example.test asks for fewer requests: going on in 15 seconds (pause 1 of up to 8)"
        )
        fake_time.sleeps.clear()
        http.get(URL)
        http.get(URL)
    assert fake_time.sleeps == [2.0, 2.0]  # five requests a second before


@respx.mock
def test_too_many_requests_end_after_twenty_minutes(fake_time):
    respx.get(URL).mock(return_value=httpx.Response(429))
    with httpx.Client() as client, pytest.raises(FetchError, match="429"):
        PoliteHttp(client, sleep=fake_time.sleep, clock=fake_time.clock).get(URL)
    assert 20 * 60 < sum(fake_time.sleeps) < 25 * 60
