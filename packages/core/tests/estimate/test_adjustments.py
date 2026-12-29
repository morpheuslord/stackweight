from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError
from support.estimating import (
    MemoryPrices,
    SimpleGraph,
    component,
    cost_model,
    make_catalog,
    resource,
)

from stackweight.estimate.adjustments import Commitment, DisplayCurrency, PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Flow
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import SnapshotHeader
from stackweight.pricing.snapshot_source import SnapshotPriceSource

GIB = 1073741824

INSTANCE = cost_model(
    "aws_instance",
    component(
        "hours",
        "730",
        filters={"instanceType": "${attrs.instance_type}", "usagetype": "*BoxUsage*"},
        unit="Hrs",
    ),
)
BUCKET = cost_model(
    "aws_s3_bucket",
    component(
        "requests",
        "usage.requests / 1000.0",
        service="AmazonS3",
        filters={"usagetype": "*Requests-Tier1"},
        qty_unit="1k requests",
        usage_keys=["requests"],
    ),
    component(
        "egress",
        "usage.egress_bytes / unit_bytes",
        service="AWSDataTransfer",
        filters={"transferType": "AWS Outbound"},
        qty_unit="GB",
        unit_bytes=GIB,
        usage_keys=["egress_bytes"],
    ),
)
VM = cost_model(
    "azurerm_linux_virtual_machine",
    component("hours", "730", service="Virtual Machines", filters={"armSkuName": "${attrs.size}"}),
    provider="azure",
)
GCE = cost_model(
    "google_compute_instance",
    component(
        "hours", "730", service="Compute Engine", filters={"description": "*N9 Instance Core*"}
    ),
    provider="gcp",
)


def prices() -> MemoryPrices:
    p = (
        MemoryPrices()
        .add("T9", "0.10", instanceType="t9.fictional", usagetype="BoxUsage:t9.fictional")
        .add(
            "T9.RI",
            "0.03",
            term="reserved",
            instanceType="t9.fictional",
            usagetype="BoxUsage:t9.fictional",
            leaseContractLength="1yr",
            purchaseOption="Partial Upfront",
            offeringClass="standard",
        )
        .add(
            "T9.RI",
            "262.80",
            unit="Quantity",
            term="reserved",
            instanceType="t9.fictional",
            usagetype="BoxUsage:t9.fictional",
            leaseContractLength="1yr",
            purchaseOption="Partial Upfront",
            offeringClass="standard",
        )
        .add("REQ", "0.005", service="AmazonS3", unit="Requests", usagetype="Requests-Tier1")
        .add(
            "OUT",
            "0.09",
            service="AWSDataTransfer",
            unit="GB",
            tier_end="10240",
            transferType="AWS Outbound",
        )
        .add(
            "OUT",
            "0.085",
            service="AWSDataTransfer",
            unit="GB",
            tier_start="10240",
            transferType="AWS Outbound",
        )
        .add(
            "D9",
            "0.20",
            provider="azure",
            service="Virtual Machines",
            region="eastus",
            unit="1 Hour",
            armSkuName="Standard_D9",
        )
        .add(
            "D9/1 Year",
            "876",
            provider="azure",
            service="Virtual Machines",
            region="eastus",
            unit="1 Hour",
            term="reserved",
            armSkuName="Standard_D9",
            reservationTerm="1 Year",
        )
        .add(
            "N9",
            "0.05",
            provider="gcp",
            service="Compute Engine",
            region="us-central1",
            unit="h",
            description="N9 Instance Core running in Americas",
        )
        .add(
            "N9C",
            "0.03",
            provider="gcp",
            service="Compute Engine",
            region="us-central1",
            unit="h",
            term="reserved",
            description="Commitment v1: N9 Instance Core",
            usageType="Commit1Yr",
        )
    )
    return p


def run(items, adjustments, usage=None, models=(INSTANCE, BUCKET, VM, GCE), flows=()):
    engine = EstimateEngine(make_catalog(models), prices())
    return engine.estimate(SimpleGraph(items), usage or {}, adjustments, flows=flows)


def web(address="aws_instance.web"):
    return resource(address, "aws_instance", {"instance_type": "t9.fictional"})


def commitment(**kw):
    data = {
        "provider": "aws",
        "kind": "reserved",
        "coverage_pct": Decimal(50),
        "term_years": 1,
        "payment": "partial_upfront",
    }
    data.update(kw)
    return Commitment.model_validate(data)


def test_discount_is_separate_negative_line():
    plain = run([web()], PricingAdjustments())
    est = run([web()], PricingAdjustments(discount_pct={"aws": Decimal(10), "gcp": Decimal(5)}))
    assert est.line_items[:-1] == plain.line_items or est.line_items[1:] == plain.line_items
    (discount,) = [i for i in est.line_items if i.component_id == "adjustment:discount"]
    assert discount.address == "adjustment.aws"
    assert discount.category == "fixed"
    assert discount.quantity == Decimal("73.00")
    assert discount.unit_price_usd == Decimal("-0.1")
    assert discount.monthly_usd == Decimal("-7.300")
    assert est.totals.total_usd == Decimal("65.700")
    assert est.totals.by_service["adjustment"] == Decimal("-7.300")


def test_zero_discount_adds_nothing():
    est = run([web()], PricingAdjustments(discount_pct={"aws": Decimal(0)}))
    assert [i.component_id for i in est.line_items] == ["hours"]


def test_commitment_covers_fraction_of_eligible_hours():
    est = run([web()], PricingAdjustments(commitments=[commitment()]))
    hours, reserved = est.line_items
    assert hours.monthly_usd == Decimal("73.00")
    assert reserved.component_id == "adjustment:reserved"
    assert reserved.address == "aws_instance.web"
    assert reserved.quantity == Decimal(365)
    # 0.03 an hour plus 262.80 upfront spread over 8760 hours = 0.06 an hour
    assert reserved.unit_price_usd == Decimal("0.06")
    assert reserved.monthly_usd == Decimal(365) * (Decimal("0.06") - Decimal("0.10"))
    assert reserved.price_skus == ["T9.RI"]
    assert est.totals.total_usd == Decimal("73.00") + reserved.monthly_usd


def test_the_unused_part_of_a_commitment_is_paid_too():
    # Half of the 730 hours at 0.06; 80% used, so 456.25 committed hours are paid.
    est = run([web()], PricingAdjustments(commitments=[commitment(used_pct=Decimal(80))]))
    reserved = est.line_items[1]
    assert reserved.unit_price_usd == Decimal("0.075")
    assert reserved.monthly_usd == Decimal("456.25") * Decimal("0.06") - Decimal("36.5")


def test_a_commitment_hardly_used_costs_more_than_it_saves():
    plan = commitment(kind="savings_plan", discount_pct=Decimal(20), used_pct=Decimal(50))
    est = run([web()], PricingAdjustments(commitments=[plan]))
    # 365 covered hours at 0.10 on demand; 730 are paid at 0.08.
    assert est.line_items[1].monthly_usd == Decimal("21.900")


@pytest.mark.parametrize("used", [0, 101])
def test_the_used_part_is_above_zero_and_at_most_all(used: int):
    with pytest.raises(ValidationError):
        commitment(used_pct=used)


def test_commitment_then_discount():
    adj = PricingAdjustments(commitments=[commitment()], discount_pct={"aws": Decimal(10)})
    est = run([web()], adj)
    discount = next(i for i in est.line_items if i.component_id == "adjustment:discount")
    assert discount.quantity == Decimal("58.40")
    assert est.totals.total_usd == Decimal("58.40") * Decimal("0.9")


_SERVERLESS = {"productName": "SQL Database General Purpose - Serverless - Compute Gen5"}


@pytest.mark.parametrize(
    ("kind", "service", "unit", "names", "covered"),
    [
        ("savings_plan", "AmazonECS", "vCPU-hour", {"usagetype": "Fargate-vCPU-Hours:perCPU"}, 1),
        ("savings_plan", "AmazonECS", "GB-hour", {"usagetype": "Fargate-GB-Hours"}, 1),
        ("savings_plan", "AmazonECS", "GB-hour", {"usagetype": "Fargate-Ephemeral-GB-Hours"}, 0),
        ("savings_plan", "AmazonEC2", "hour", {"usagetype": "DedicatedUsage:m9.large"}, 1),
        ("reserved", "AmazonRDS", "hour", {"usagetype": "APS3-MirrorUsage:db.m9.large"}, 1),
        ("savings_plan", "AmazonRDS", "hour", {"usagetype": "APS3-MirrorUsage:db.m9.large"}, 0),
        ("reserved", "SQL Database", "vCore-hour", _SERVERLESS, 0),
        ("reserved", "SQL Database", "hour", {"productName": "SQL Database - Compute Gen5"}, 1),
        ("savings_plan", "Virtual Machines", "hour", {"skuName": "D9s v9 Spot"}, 0),
        ("savings_plan", "Virtual Machines", "hour", {"skuName": "D9s v9"}, 1),
    ],
)
def test_what_an_agreed_percentage_covers(kind, service, unit, names, covered):
    aws = service.startswith("Amazon")
    provider, type_ = ("aws", "aws_thing") if aws else ("azure", "azurerm_thing")
    region = "ap-south-1" if aws else "eastus"
    names = names if aws else {"serviceName": service, **names}
    model = cost_model(
        type_,
        component("use", "730", service=service, filters=names, qty_unit=unit),
        provider=provider,
    )
    source = MemoryPrices().add(
        "P", "1", provider=provider, service=service, region=region, **names
    )
    agreed = commitment(provider=provider, kind=kind, coverage_pct=100, discount_pct=30)
    est = EstimateEngine(make_catalog([model]), source).estimate(
        SimpleGraph([resource(f"{type_}.t", region=region)]),
        {},
        PricingAdjustments(commitments=[agreed]),
    )
    assert est.totals.total_usd == (511 if covered else 730)


def test_commitment_skips_usage_and_hidden_items():
    usage = {"aws_s3_bucket.b": {"requests": 1e6, "egress_bytes": 0.0}}
    est = run([resource("aws_s3_bucket.b")], PricingAdjustments(commitments=[commitment()]), usage)
    assert all(not i.component_id.startswith("adjustment") for i in est.line_items)


def test_commitment_price_missing_is_reported_not_silent():
    est = run([web()], PricingAdjustments(commitments=[commitment(payment="all_upfront")]))
    line = next(i for i in est.line_items if i.address == "adjustment.aws")
    assert not line.priced
    assert line.reason == (
        "commitment_price_not_found: no reserved prices for any of 1 eligible components"
    )


def test_aws_savings_plan_not_in_price_list_is_reported():
    est = run([web()], PricingAdjustments(commitments=[commitment(kind="savings_plan")]))
    line = next(i for i in est.line_items if i.address == "adjustment.aws")
    assert line.reason == (
        "commitment_price_not_found: no savings_plan prices for any of 1 eligible components; "
        "add the service AWSComputeSavingsPlan to the prices or give the plan's discount_pct"
    )


@pytest.mark.parametrize(
    ("payment", "years", "rate"),
    [("no_upfront", 1, "0.07"), ("all_upfront", 3, "0.04")],
)
def test_aws_savings_plan_takes_the_rate_filed_for_the_on_demand_price(payment, years, rate):
    machine = PriceRow(
        provider="aws",
        service="AmazonEC2",
        sku="ONDEMAND9.JRTCKXETXF",
        region="us-east-1",
        unit="Hrs",
        usd_per_unit=Decimal("0.10"),
        term="on_demand",
        attributes={"instanceType": "t9.fictional", "usagetype": "BoxUsage:t9.fictional"},
        effective_from=date(2026, 12, 1),
    )

    def plan(sku: str, payment: str, years: int, usd: str) -> PriceRow:
        return machine.model_copy(
            update={
                "service": "AWSComputeSavingsPlan",
                "sku": f"{sku}.PLAN",
                "usd_per_unit": Decimal(usd),
                "term": "savings_plan",
                "attributes": {
                    "discountedSku": sku,
                    "leaseContractLength": f"{years}yr",
                    "purchaseOption": payment,
                },
            }
        )

    rows = [
        machine,
        plan("ONDEMAND9", "No Upfront", 1, "0.07"),
        plan("ONDEMAND9", "All Upfront", 3, "0.04"),
        plan("OTHER9", "No Upfront", 1, "0.01"),
        plan("OTHER9", "All Upfront", 3, "0.01"),
    ]
    header = SnapshotHeader(
        provider="aws",
        source="test",
        created_at=datetime(2026, 12, 28, tzinfo=UTC),
        row_count=len(rows),
        sha256_of_rows="0" * 64,
    )
    source = SnapshotPriceSource({"aws": header}, rows)
    engine = EstimateEngine(make_catalog([INSTANCE]), source)
    bought = commitment(kind="savings_plan", payment=payment, term_years=years)
    est = engine.estimate(SimpleGraph([web()]), {}, PricingAdjustments(commitments=[bought]))
    line = next(i for i in est.line_items if i.component_id == "adjustment:savings_plan")
    assert (line.quantity, line.unit_price_usd) == (365, Decimal(rate))
    assert line.monthly_usd == 365 * (Decimal(rate) - Decimal("0.10"))
    assert line.price_skus == ["ONDEMAND9.PLAN"]


def test_azure_reservation_price_spread_over_term():
    vm = resource("azurerm_linux_virtual_machine.v", attrs={"size": "Standard_D9"}, region="eastus")
    est = run(
        [vm], PricingAdjustments(commitments=[commitment(provider="azure", coverage_pct=100)])
    )
    line = next(i for i in est.line_items if i.component_id == "adjustment:reserved")
    assert line.unit_price_usd == Decimal("0.1")  # 876 for 8760 hours
    assert line.monthly_usd == Decimal(730) * (Decimal("0.1") - Decimal("0.20"))


def test_gcp_committed_use():
    vm = resource("google_compute_instance.i", region="us-central1")
    est = run([vm], PricingAdjustments(commitments=[commitment(provider="gcp", coverage_pct=100)]))
    line = next(i for i in est.line_items if i.component_id == "adjustment:reserved")
    assert line.monthly_usd == Decimal(730) * (Decimal("0.03") - Decimal("0.05"))


def test_commitment_for_provider_without_resources_adds_nothing():
    est = run([web()], PricingAdjustments(commitments=[commitment(provider="gcp")]))
    assert [i.component_id for i in est.line_items] == ["hours"]


def test_range_scales_usage_only():
    usage = {"aws_s3_bucket.b": {"requests": 2_000_000.0, "egress_bytes": 10_000.0 * GIB}}
    est = run([web(), resource("aws_s3_bucket.b")], PricingAdjustments(), usage)
    fixed = Decimal("73.00")
    requests = Decimal("2000.0") * Decimal("0.005")
    assert est.totals.total_usd == fixed + requests + Decimal("10000.0") * Decimal("0.09")
    low, high = est.range_usd
    assert low == fixed + requests * Decimal("0.7") + Decimal("7000.00") * Decimal("0.09")
    # at 1.5x egress crosses into the second tier
    high_egress = Decimal(10240) * Decimal("0.09") + Decimal("4760.0") * Decimal("0.085")
    assert high == fixed + requests * Decimal("1.5") + high_egress


def test_range_includes_scaled_flow_hidden_items_and_discount():
    from support.estimating import hidden_rule

    rule = hidden_rule(
        {
            "id": "aws.internet_egress",
            "provider": "aws",
            "scope": "flow",
            "applies_to": ["*"],
            "when": "flow.leaves_provider",
            "components": [
                {
                    "id": "out",
                    "unit": "GB",
                    "unit_bytes": GIB,
                    "quantity": "flow.bytes_per_month / unit_bytes",
                    "price": {
                        "service": "AWSDataTransfer",
                        "filters": {"transferType": "AWS Outbound"},
                    },
                }
            ],
        }
    )
    engine = EstimateEngine(make_catalog([INSTANCE], hidden=[rule]), prices())
    flows = [Flow(source="aws_instance.web", target="internet", bytes_per_month=100.0 * GIB)]
    adj = PricingAdjustments(discount_pct={"aws": Decimal(50)}, range_low=0.5, range_high=2)
    est = engine.estimate(SimpleGraph([web()]), {}, adj, flows=flows)
    out = Decimal("100.0") * Decimal("0.09")
    assert est.totals.total_usd == (Decimal("73.00") + out) / 2
    assert est.range_usd == (
        (Decimal("73.00") + out * Decimal("0.5")) / 2,
        (Decimal("73.00") + out * 2) / 2,
    )


def test_range_none_when_scaled_quantity_passes_last_tier():
    p = prices().add(
        "CAP",
        "1",
        service="AmazonS3",
        unit="Requests",
        tier_end="3000",
        usagetype="Requests-Capped",
    )
    model = cost_model(
        "aws_s3_bucket",
        component(
            "r",
            "usage.requests / 1000.0",
            service="AmazonS3",
            filters={"usagetype": "*Requests-Capped"},
            usage_keys=["requests"],
        ),
    )
    usage = {"aws_s3_bucket.b": {"requests": 2_500_000.0}}
    est = EstimateEngine(make_catalog([model]), p).estimate(
        SimpleGraph([resource("aws_s3_bucket.b")]), usage, PricingAdjustments()
    )
    assert est.totals.total_usd == Decimal("2500.0")
    assert est.range_usd is None


def test_display_currency_does_not_change_usd_totals():
    usage = {"aws_s3_bucket.b": {"requests": 2_000_000.0, "egress_bytes": 0.0}}
    items = [web(), resource("aws_s3_bucket.b")]
    plain = run(items, PricingAdjustments(), usage)
    display = DisplayCurrency(code="INR", usd_rate=Decimal("85.50"), rate_date=date(2026, 12, 1))
    est = run(items, PricingAdjustments(display=display), usage)
    assert est.totals == plain.totals
    assert est.line_items == plain.line_items
    assert est.range_usd == plain.range_usd
    assert est.display is not None
    assert est.display.code == "INR"
    assert est.display.total == plain.totals.total_usd * Decimal("85.50")
    assert est.display.range == (
        plain.range_usd[0] * Decimal("85.50"),
        plain.range_usd[1] * Decimal("85.50"),
    )
    assert est.display.note == "converted at 85.50 on 2026-12-01"
    assert plain.display is None


def test_display_without_range_uses_total():
    from stackweight.estimate.settle import display_total

    display = DisplayCurrency(code="EUR", usd_rate=Decimal("0.9"), rate_date=date(2026, 12, 1))
    shown = display_total(Decimal(10), None, display)
    assert shown.range == (Decimal("9.0"), Decimal("9.0"))


def test_commitments_cannot_cover_more_than_all_hours():
    with pytest.raises(ValidationError, match="more than 100 percent"):
        PricingAdjustments(
            commitments=[
                commitment(coverage_pct=Decimal(60)),
                commitment(kind="savings_plan", coverage_pct=Decimal(50)),
            ]
        )
