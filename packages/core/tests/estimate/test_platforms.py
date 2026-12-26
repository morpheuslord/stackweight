"""An app on several platforms, priced from the copied pages and checked by hand.

The usage is in ``fixtures/stacks/terraform/platforms/usage.yaml``. Each total below is
worked out from the providers' published prices in its comment.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from support.platform_prices import catalog, price_source

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.files import load_usage
from stackweight.estimate.model import Estimate, LineItem
from stackweight.graph.build import build_graph
from stackweight.models.values import Source
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

STACK = Path(__file__).parents[1] / "fixtures" / "stacks" / "terraform" / "platforms"


def _estimate(
    tmp_path: Path, stack: Path = STACK, usage: dict[str, dict[str, float]] | None = None
) -> Estimate:
    graph = build_graph(parse_stack(stack, ParseOptions()), catalog())
    figures = usage
    if figures is None:
        figures = load_usage((STACK / "usage.yaml").read_text(encoding="utf-8"))
    engine = EstimateEngine(catalog(), price_source(tmp_path))
    return engine.estimate(graph, figures, PricingAdjustments())


def _write(tmp_path: Path, text: str) -> Path:
    stack = tmp_path / "stack"
    stack.mkdir()
    (stack / "main.tf").write_text(text, encoding="utf-8")
    return stack


def _item(estimate: Estimate, address: str, component: str) -> LineItem:
    (item,) = [
        i for i in estimate.line_items if (i.address, i.component_id) == (address, component)
    ]
    return item


@pytest.mark.parametrize(
    ("provider", "monthly"),
    [
        # Pro plan 25; Workers Paid 5, requests (30M - 10M) x 0.30/M = 6, CPU (90M - 30M) x
        # 0.02/M = 1.20; R2 storage (510 - 10) x 0.0185 = 9.25, writes 0.2M over the free
        # million billed as one whole million = 4.50, reads (25M - 10M) x 0.36/M = 5.40
        ("cloudflare", "56.35"),
        # M30 is 0.58 an hour for the three nodes: 0.58 x 730
        ("mongodbatlas", "423.40"),
        # 0.5 units x 730 h x 0.106 = 38.69, 40 GB x 0.35 = 14, (600 - 500) GB x 0.09 = 9
        ("neon", "61.69"),
        # Pro 25, Small 0.0206 x 730 = 15.038 less the 10 credit, disk (28 - 8) x 0.125 =
        # 2.50, egress (300 - 250) x 0.09 = 4.50
        ("supabase", "37.038"),
        # 60M commands x 0.20/100K = 120, 3 GB x 0.25 = 0.75, (250 - 200) GB x 0.03 = 1.50
        ("upstash", "122.25"),
        # Plan 20 less its 20 credit; Mumbai rates: 20M requests x 2.20/M = 44, 1500 GB x
        # 0.20 = 300, 50 GB x 0.25 = 12.50, 100M CPU ms = 27.778 h x 0.14 = 3.8889, 5M
        # calls x 0.60/M = 3, 5M x 0.12 s x 2 GB = 333.33 GB-h x 0.0116 = 3.8667
        ("vercel", "367.2556"),
    ],
)
def test_each_platform_matches_its_published_prices(
    tmp_path: Path, provider: str, monthly: str
) -> None:
    total = _estimate(tmp_path).totals.by_provider[provider]
    assert total.quantize(Decimal("0.0001")) == Decimal(monthly).quantize(Decimal("0.0001"))


def test_everything_in_the_stack_is_priced(tmp_path: Path) -> None:
    estimate = _estimate(tmp_path)
    assert [i for i in estimate.line_items if not i.priced] == []
    assert estimate.totals.total_usd is not None
    assert round(estimate.totals.total_usd, 2) == Decimal("1067.98")


def test_a_plan_the_code_does_not_name_is_assumed(tmp_path: Path) -> None:
    estimate = _estimate(tmp_path)
    fees = [i for i in estimate.line_items if i.component_id == "adjustment:account_fee"]
    assert {i.address for i in fees} == {
        "adjustment.cloudflare",
        "adjustment.supabase",
        "adjustment.vercel",
    }
    assert all(i.input_sources == {"plan": Source.ASSUMED} for i in fees)
    assert {i.rule_id for i in fees} == {
        "cloudflare.account.workers_paid",
        "supabase.account.pro_plan",
        "vercel.account.pro_plan",
    }


def test_a_credit_never_pays_more_than_was_used(tmp_path: Path) -> None:
    usage = {"vercel_project.web": {"requests_per_month": 1_000_000.0, "bytes_out_per_month": 1e9}}
    estimate = _estimate(tmp_path, usage=usage)
    credits = {
        i.address: i.monthly_usd
        for i in estimate.line_items
        if i.component_id == "adjustment:account_credit"
    }
    # one million requests at 2.20 and 1 GB at 0.20
    assert credits["adjustment.vercel"] == Decimal("-2.40")
    assert credits["adjustment.supabase"] == Decimal(-10)


def test_a_credit_is_taken_off_the_charges_it_pays_for(tmp_path: Path) -> None:
    estimate = _estimate(tmp_path)
    assert all(amount >= 0 for amount in estimate.totals.by_category.values())
    assert sum(estimate.totals.by_category.values()) == estimate.totals.total_usd


def test_missing_usage_is_unknown_and_never_zero(tmp_path: Path) -> None:
    estimate = _estimate(tmp_path, usage={})
    storage = _item(estimate, "cloudflare_r2_bucket.media", "storage")
    assert not storage.priced
    assert storage.monthly_usd is None
    assert storage.reason is not None
    assert "usage" in storage.reason


def test_an_enterprise_plan_has_no_published_price(tmp_path: Path) -> None:
    stack = _write(
        tmp_path,
        'resource "cloudflare_zone" "z" {\n  zone = "example.com"\n  plan = "enterprise"\n}\n',
    )
    item = _item(_estimate(tmp_path, stack, {}), "cloudflare_zone.z", "enterprise_plan")
    assert not item.priced
    assert item.monthly_usd is None


@pytest.mark.parametrize(
    ("cluster", "monthly"),
    [
        # Flex starts at 8 a month up to 100 operations a second
        (
            'provider_name = "FLEX"\n backing_provider_name = "AWS"\n region_name = "US_EAST_1"\n'
            " priority = 7",
            "8.00",
        ),
        # Five M10 nodes on Azure: two thirds more than the three-node price of 0.08
        (
            'provider_name = "AZURE"\n region_name = "US_EAST_2"\n priority = 7\n'
            ' electable_specs = { instance_size = "M10", node_count = 5 }',
            "97.33",
        ),
        (
            'provider_name = "GCP"\n region_name = "CENTRAL_US"\n priority = 7\n'
            ' electable_specs = { instance_size = "M30", node_count = 3 }',
            "350.40",
        ),
    ],
)
def test_atlas_clusters_on_each_cloud(tmp_path: Path, cluster: str, monthly: str) -> None:
    stack = _write(
        tmp_path,
        'resource "mongodbatlas_advanced_cluster" "c" {\n project_id = "p"\n name = "c"\n'
        ' cluster_type = "REPLICASET"\n replication_specs = [{ region_configs = [{\n'
        f"{cluster}\n }}] }}]\n}}\n",
    )
    estimate = _estimate(tmp_path, stack, {})
    assert estimate.totals.total_usd is not None
    assert round(estimate.totals.total_usd, 2) == Decimal(monthly)


def test_a_region_without_a_published_price_says_so(tmp_path: Path) -> None:
    nodes = _item(_estimate(tmp_path), "mongodbatlas_advanced_cluster.catalogue", "nodes_aws")
    assert nodes.input_sources["price_region"] == Source.ASSUMED


def test_platforms_without_published_prices_stay_unknown(tmp_path: Path) -> None:
    stack = _write(
        tmp_path,
        'resource "snowflake_warehouse" "w" {\n  name = "w"\n  warehouse_size = "SMALL"\n}\n'
        'resource "databricks_sql_endpoint" "s" {\n  name = "s"\n  cluster_size = "Small"\n}\n',
    )
    usage = {
        "snowflake_warehouse.w": {"running_hours_per_month": 100.0},
        "databricks_sql_endpoint.s": {"running_hours_per_month": 100.0},
    }
    estimate = _estimate(tmp_path, stack, usage)
    assert estimate.line_items
    assert all(not i.priced and i.monthly_usd is None for i in estimate.line_items)


def test_old_cloudflare_names_are_the_same_resources(tmp_path: Path) -> None:
    stack = _write(
        tmp_path,
        'resource "cloudflare_worker_script" "w" {\n  account_id = "a"\n  name = "w"\n'
        '  content = "x"\n}\n',
    )
    usage = {
        "cloudflare_workers_script.w": {"invocations_per_month": 1e6, "cpu_ms_per_month": 1e6},
        "cloudflare_worker_script.w": {"invocations_per_month": 1e6, "cpu_ms_per_month": 1e6},
    }
    estimate = _estimate(tmp_path, stack, usage)
    assert {i.monthly_usd for i in estimate.line_items if i.component_id == "requests"} == {
        Decimal("0.3000000")
    }
