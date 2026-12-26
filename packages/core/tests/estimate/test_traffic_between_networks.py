"""What data between clouds and platforms costs, by where each end really runs.

AWS rates are the live ap-south-1 rows of 2026-12-23; the other rates come from the copied
pages. AWS counts a GB as 2^30 bytes, the platforms as 10^9.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from support.estimating import MemoryPrices, SimpleGraph, resource
from support.platform_prices import catalog, price_source

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Flow
from stackweight.graph.hosting import Hosting, atlas_region, hosting_of
from stackweight.models.resource import Resource
from stackweight.pricing.fetchers import PriceRow

ROWS = Path(__file__).parents[1] / "fixtures" / "pricing" / "snapshots" / "aws_transfer_rows.jsonl"
GIB_100 = 100 * 1024.0**3

API = resource("aws_instance.api", region="ap-south-1", zone="ap-south-1a")
FN = resource("aws_lambda_function.fn", region="ap-south-1")
FAR = resource("aws_instance.far", region="us-east-1", zone="us-east-1a")


def _platform(address: str, provider: str, region: str, **attrs: object) -> Resource:
    return resource(address, attrs=attrs, provider=provider, region=region)


NEAR_DB = _platform("supabase_project.near", "supabase", "ap-south-1")
FAR_DB = _platform("supabase_project.far", "supabase", "us-east-1")
NEON = _platform("neon_project.db", "neon", "aws-ap-south-1")
R2 = _platform("cloudflare_r2_bucket.media", "cloudflare", "global")
ATLAS = _platform(
    "mongodbatlas_advanced_cluster.c",
    "mongodbatlas",
    "ap-south-1",
    cloud_provider="aws",
    cluster_kind="dedicated",
)
FLEX = _platform(
    "mongodbatlas_advanced_cluster.f",
    "mongodbatlas",
    "ap-south-1",
    cloud_provider="aws",
    cluster_kind="flex",
)


def _charges(tmp_path: Path, source: Resource, target: Resource | str) -> dict[str, Decimal]:
    rows = [PriceRow.model_validate(json.loads(x)) for x in ROWS.read_text("utf-8").splitlines()]
    items = [source] if isinstance(target, str) else [source, target]
    name = target if isinstance(target, str) else target.address
    flow = Flow(source=source.address, target=name, bytes_per_month=GIB_100)
    engine = EstimateEngine(catalog(), price_source(tmp_path, rows))
    estimate = engine.estimate(SimpleGraph(items), {}, PricingAdjustments(), [flow])
    out = {}
    for item in estimate.line_items:
        if item.flow is not None:
            assert item.priced, item.reason
            assert item.rule_id is not None
            assert item.monthly_usd is not None
            out[item.rule_id] = round(item.monthly_usd, 4)
    return out


@pytest.mark.parametrize(
    ("source", "target", "expected"),
    [
        # 100 GB at the first internet tier, 0.1093
        pytest.param(API, "internet", {"aws.internet_egress": "10.93"}, id="internet"),
        pytest.param(FN, "api.stripe.com", {"aws.internet_egress": "10.93"}, id="lambda-api"),
        pytest.param(API, R2, {"aws.internet_egress": "10.93"}, id="cloudflare"),
        # The project runs in AWS in the same region: 0.01 per GB in each direction
        pytest.param(API, NEAR_DB, {"aws.regional_public_transfer": "1.00"}, id="same-region"),
        pytest.param(NEAR_DB, API, {"aws.regional_public_transfer": "1.00"}, id="same-region-in"),
        pytest.param(FN, NEON, {"aws.regional_public_transfer": "1.00"}, id="neon"),
        # Mumbai to N. Virginia is 0.086
        pytest.param(API, FAR_DB, {"aws.inter_region_transfer": "8.60"}, id="other-region"),
        pytest.param(API, FAR, {"aws.inter_region_transfer": "8.60"}, id="own-other-region"),
        # Data coming in to AWS is free, and R2 sends for free
        pytest.param(R2, API, {}, id="from-r2"),
        pytest.param(FAR_DB, API, {}, id="from-far-db"),
        # Atlas passes on 0.01 for data sent in the region (107.37 decimal GB)
        pytest.param(
            ATLAS,
            API,
            {"aws.regional_public_transfer": "1.00", "mongodbatlas.data_transfer": "1.0737"},
            id="atlas",
        ),
        pytest.param(FLEX, API, {"aws.regional_public_transfer": "1.00"}, id="atlas-flex"),
    ],
)
def test_transfer_is_charged_by_where_each_end_runs(
    tmp_path: Path, source: Resource, target: Resource | str, expected: dict[str, str]
) -> None:
    assert _charges(tmp_path, source, target) == {k: Decimal(v) for k, v in expected.items()}


def test_the_aws_internet_allowance_covers_only_internet_transfer(tmp_path: Path) -> None:
    """Regional and inter-region transfer do not draw on the 100 GB a month that is free."""
    rows = [PriceRow.model_validate(json.loads(x)) for x in ROWS.read_text("utf-8").splitlines()]
    engine = EstimateEngine(catalog(), price_source(tmp_path, rows))
    flows = [
        Flow(source=API.address, target=t, bytes_per_month=GIB_100)
        for t in ("internet", FAR_DB.address)
    ]
    estimate = engine.estimate(SimpleGraph([API, FAR_DB]), {}, PricingAdjustments(), flows)
    saved = [i.monthly_usd for i in estimate.line_items if "free_allowance" in i.component_id]
    assert [round(s, 2) for s in saved if s is not None] == [Decimal("-10.93")]


@pytest.mark.parametrize(
    ("item", "region", "expected"),
    [
        (_platform("vercel_project.w", "vercel", "bom1"), "bom1", Hosting("aws", "ap-south-1")),
        (_platform("neon_project.a", "neon", "x"), "azure-eastus2", Hosting("azure", "eastus2")),
        (R2, "global", Hosting("cloudflare", None)),
        (API, "ap-south-1", Hosting("aws", "ap-south-1")),
    ],
)
def test_where_a_platform_runs(item: Resource, region: str, expected: Hosting) -> None:
    assert hosting_of(item, region) == expected


def test_atlas_region_names() -> None:
    assert atlas_region("aws", "EU_WEST_1") == "eu-west-1"
    assert atlas_region("gcp", "WESTERN_EUROPE") == "europe-west1"
    assert atlas_region("azure", "UK_SOUTH") == "uksouth"
    assert atlas_region("azure", "MARS") is None


def test_azure_and_google_cloud_charge_other_regions_their_own_rate() -> None:
    """Central India to another region is 0.08 per GB; the internet rate comes after 100 GB."""
    mgn = "Rtn Preference: MGN"
    prices = (
        MemoryPrices()
        .add(
            "az-region",
            "0.08",
            provider="azure",
            service="Bandwidth",
            region="centralindia",
            productName=mgn,
            meterName="Standard Inter-Region Data Transfer",
        )
        .add(
            "az-out",
            "0.12",
            provider="azure",
            service="Bandwidth",
            region="centralindia",
            productName=mgn,
            meterName="Standard Data Transfer Out",
        )
        .add(
            "gcp-region",
            "0.08",
            provider="gcp",
            service="Compute Engine",
            region="asia-south1",
            usageType="OnDemand",
            description="Network Inter Region Data Transfer Out from Mumbai to EMEA",
        )
    )
    vm = resource("azurerm_linux_virtual_machine.vm", region="centralindia")
    atlas = _platform(
        "mongodbatlas_advanced_cluster.az",
        "mongodbatlas",
        "eastus2",
        cloud_provider="azure",
        cluster_kind="flex",
    )
    gce = resource("google_compute_instance.a", region="asia-south1", zone="asia-south1-a")
    far = resource("google_compute_instance.b", region="europe-west1", zone="europe-west1-b")
    graph = SimpleGraph([vm, atlas, gce, far])
    flows = [
        Flow(source=vm.address, target=atlas.address, bytes_per_month=GIB_100),
        Flow(source=gce.address, target=far.address, bytes_per_month=GIB_100),
        Flow(source=vm.address, target="internet", bytes_per_month=GIB_100),
    ]
    estimate = EstimateEngine(catalog(), prices).estimate(graph, {}, PricingAdjustments(), flows)
    found = {
        (i.address, i.rule_id, i.component_id): i.monthly_usd
        for i in estimate.line_items
        if i.flow is not None
    }
    assert found == {
        (vm.address, "azure.inter_region_transfer", "inter_region_transfer"): Decimal("8.00"),
        (vm.address, "azure.bandwidth_egress", "internet_egress"): Decimal("12.00"),
        (gce.address, "gcp.egress", "inter_region_egress"): Decimal("8.00"),
    }


@pytest.mark.parametrize(
    ("source", "target", "usd"),
    [
        ("eastus", "westus2", "2.00"),
        ("westeurope", "northeurope", "2.00"),
        ("eastus", "westeurope", "4.75"),
        ("northeurope", "southeastasia", "4.75"),
        ("southeastasia", "eastus", "8.00"),
    ],
)
def test_azure_charges_more_between_continents(source: str, target: str, usd: str) -> None:
    """https://azure.microsoft.com/en-us/pricing/details/bandwidth/: 0.05 from North America or
    Europe to other continents (the price list gives the first 5 GB for nothing)."""
    prices = MemoryPrices()
    for region, own in (("eastus", "0.02"), ("westeurope", "0.02"), ("northeurope", "0.02"),
                        ("southeastasia", "0.08")):  # fmt: skip
        prices.add(
            f"az-{region}",
            own,
            provider="azure",
            service="Bandwidth",
            region=region,
            productName="Rtn Preference: MGN",
            meterName="Standard Inter-Region Data Transfer",
        )
    for start, end, dollars in (("0", "5", "0"), ("5", None, "0.05")):
        prices.add(
            "az-far",
            dollars,
            provider="azure",
            service="Bandwidth",
            region="Intercontinental",
            tier_start=start,
            tier_end=end,
            productName="Bandwidth Inter-Region",
            meterName="Inter Continent Data Transfer Out - NAM or EU To Any",
        )
    a = resource("azurerm_linux_virtual_machine.a", region=source)
    b = resource("azurerm_storage_account.b", region=target)
    flows = [Flow(source=a.address, target=b.address, bytes_per_month=GIB_100)]
    estimate = EstimateEngine(catalog(), prices).estimate(
        SimpleGraph([a, b]), {}, PricingAdjustments(), flows
    )
    (line,) = [i for i in estimate.line_items if i.flow is not None]
    assert line.monthly_usd == Decimal(usd)
