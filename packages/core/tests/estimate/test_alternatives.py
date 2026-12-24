"""Alternatives shown next to the estimate (pricing gaps 8 and 11)."""

from __future__ import annotations

from decimal import Decimal

from support.estimating import MemoryPrices, SimpleGraph, resource

from stackweight.catalog import Catalog
from stackweight.estimate.alternatives import alternatives
from stackweight.estimate.model import Flow, LineItem

CDN = "aws_cloudfront_distribution.web"
GIB = 1024**3
CATALOG = Catalog.load_builtin()


def _line(address: str, component: str, usd: str | None, **extra: object) -> LineItem:
    return LineItem(
        address=address,
        component_id=component,
        category="usage" if "rule_id" not in extra else "hidden",
        quantity=Decimal(1),
        unit="GB",
        unit_price_usd=Decimal(usd) if usd is not None else None,
        monthly_usd=Decimal(usd) if usd is not None else None,
        priced=usd is not None,
        **extra,  # type: ignore[arg-type]
    )


def _cdn(requests: float, gb: float, lines: list[LineItem]) -> list:
    graph = SimpleGraph([resource(CDN)])
    usage = {CDN: {"requests_per_month": requests, "bytes_out_per_month": gb * GIB}}
    return alternatives(graph, usage, lines, CATALOG, MemoryPrices())


def test_the_cheapest_plan_that_fits_is_offered_with_its_saving() -> None:
    lines = [_line(CDN, "data_out", "900"), _line(CDN, "https_requests", "300")]
    lines.append(_line(CDN, "data_to_origin_united_states", "15"))
    (offer,) = _cdn(222e6, 8700, lines)
    assert offer.id == "aws.cloudfront_flat_rate.premium"
    assert offer.replaces_usd == Decimal(1215)
    assert offer.saving_usd == Decimal(215)
    assert offer.replaces == ["data_out", "data_to_origin_united_states", "https_requests"]


def test_a_small_site_fits_a_cheaper_plan() -> None:
    (offer,) = _cdn(5e6, 400, [_line(CDN, "data_out", "40"), _line(CDN, "https_requests", "6")])
    assert (offer.id, offer.saving_usd) == ("aws.cloudfront_flat_rate.pro", Decimal(31))


def test_no_plan_when_it_saves_nothing_or_the_usage_does_not_fit() -> None:
    assert _cdn(5e6, 10, [_line(CDN, "data_out", "1"), _line(CDN, "https_requests", "6")]) == []
    assert _cdn(9e8, 100, [_line(CDN, "data_out", "5000")]) == []
    assert _cdn(1e6, 10, [_line(CDN, "data_out", None)]) == []


def test_s3_gateway_endpoint_saves_the_nat_processing_of_s3_traffic() -> None:
    nat, bucket, api = "aws_nat_gateway.nat", "aws_s3_bucket.b", "aws_instance.api"
    flow = Flow(source=api, target=bucket, via=nat, bytes_per_month=GIB)
    processing = _line(api, "data_processed", "7.5", rule_id="aws.nat_data_processing", flow=flow)
    items = [resource(nat), resource(bucket), resource(api)]
    (offer,) = alternatives(SimpleGraph(items), {}, [processing], CATALOG, MemoryPrices())
    assert (offer.id, offer.address, offer.saving_usd) == (
        "aws.s3_gateway_endpoint",
        nat,
        Decimal("7.5"),
    )
    endpoint = resource("aws_vpc_endpoint.s3", attrs={"service_name": "com.amazonaws.us-east-1.s3"})
    assert (
        alternatives(SimpleGraph([*items, endpoint]), {}, [processing], CATALOG, MemoryPrices())
        == []
    )
