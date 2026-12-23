"""Usage the estimate engine derives before pricing (stackweight.estimate.derived)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from support.estimating import SimpleGraph, resource
from support.fixture_snapshot import realistic_snapshot

from stackweight.catalog import Catalog
from stackweight.catalog.filters import cached_expression
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.derived import UsageContext, derive_usage
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate, LineItem
from stackweight.load.drivers import LoadInputs
from stackweight.pricing.edge import EDGE_GEOGRAPHY, check_viewers, edge_geography
from stackweight.pricing.snapshot_source import SnapshotPriceSource

GIB = 1024**3
CDN = "aws_cloudfront_distribution.web"


@pytest.fixture(scope="module")
def engine(tmp_path_factory: pytest.TempPathFactory) -> EstimateEngine:
    path = realistic_snapshot(tmp_path_factory.mktemp("prices"))
    return EstimateEngine(Catalog.load_builtin(), SnapshotPriceSource.load([path]))


def _cdn_estimate(
    engine: EstimateEngine, figures: dict[str, float], context: UsageContext | None = None
) -> Estimate:
    graph = SimpleGraph([resource(CDN, region="ap-south-1")])
    return engine.estimate(graph, {CDN: figures}, PricingAdjustments(), context=context)


def _lines(estimate: Estimate) -> dict[str, LineItem]:
    return {li.component_id: li for li in estimate.line_items if li.address == CDN}


def test_data_sent_to_the_origin_is_priced_from_bytes_in(engine: EstimateEngine) -> None:
    lines = _lines(
        _cdn_estimate(
            engine,
            {
                "bytes_out_per_month": 100 * GIB,
                "requests_per_month": 1e6,
                "bytes_to_origin_per_month": 10 * GIB,
            },
        )
    )
    origin = lines["data_to_origin"]
    assert origin.priced and origin.quantity == Decimal(10)
    assert origin.monthly_usd == Decimal("1.6")
    assert set(lines) == {"data_out", "https_requests", "data_to_origin"}


def test_no_origin_line_without_uploads(engine: EstimateEngine) -> None:
    estimate = _cdn_estimate(engine, {"bytes_out_per_month": GIB, "requests_per_month": 10})
    assert set(_lines(estimate)) == {"data_out", "https_requests"}
    assert all(li.priced for li in estimate.line_items)


def test_viewers_elsewhere_are_priced_in_their_own_edge_geography(
    engine: EstimateEngine,
) -> None:
    context = UsageContext(viewers={"india": 0.4, "united_states": 0.6})
    figures = {
        "bytes_out_per_month": 100 * GIB,
        "requests_per_month": 1e6,
        "bytes_to_origin_per_month": 10 * GIB,
    }
    lines = _lines(_cdn_estimate(engine, figures, context))
    assert lines["data_out"].quantity == Decimal(40)
    assert lines["data_out_united_states"].quantity == Decimal(60)
    assert lines["data_out_united_states"].monthly_usd == Decimal("5.1")
    assert lines["https_requests_united_states"].quantity == Decimal(600000)
    assert lines["data_to_origin_united_states"].monthly_usd == Decimal("0.12")
    assert lines["data_to_origin"].quantity == Decimal(4)
    assert not [c for c in lines if c.endswith("_europe")]


def test_viewer_shares_fill_only_cdn_distributions() -> None:
    graph = SimpleGraph(
        [resource(CDN, region="ap-south-1"), resource("aws_s3_bucket.b", region="ap-south-1")]
    )
    out = derive_usage(graph, {}, UsageContext(viewers={"europe": 1.0}))
    assert out == {CDN: {"viewer_share_home": 0.0, "viewer_share_europe": 1.0}}


def test_viewer_mix_is_checked() -> None:
    assert check_viewers({"india": 0.5, "europe": 0.5}) == {"india": 0.5, "europe": 0.5}
    with pytest.raises(ValueError, match="add up to 1"):
        check_viewers({"india": 0.5})
    with pytest.raises(ValueError, match="unknown viewer geography 'mars'"):
        check_viewers({"mars": 1.0})
    with pytest.raises(ValueError, match="add up to 1"):
        LoadInputs(viewers={"europe": 0.7})


@pytest.mark.parametrize(
    "region",
    sorted({p + "1" for p, _ in EDGE_GEOGRAPHY} | {"ap-south-2", "cn-north-1", "il-central-1"}),
)
def test_the_cost_model_picks_the_home_geography_like_the_fetcher(region: str) -> None:
    model = Catalog.load_builtin().cost_model("aws_cloudfront_distribution")
    assert model is not None
    data_out = next(c for c in model.components if c.id == "data_out")
    template = data_out.price.filters["usagetype_prefix"]
    code = cached_expression(template.removeprefix("${").removesuffix("}-")).evaluate(
        {"region": region}
    )
    assert code == (edge_geography(region) or "none")
