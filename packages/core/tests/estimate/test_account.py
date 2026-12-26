"""Account-wide price tiers and free allowances (stackweight.estimate.account)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from support.estimating import resource

from stackweight.catalog.schema import AllowanceSwitch, FreeAllowance
from stackweight.estimate.account import (
    FREE_ALLOWANCE_ID,
    AccountPricing,
    Category,
    allowance_label,
    allowances_for,
)
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.components import PricedComponent
from stackweight.estimate.coverage import compute_totals
from stackweight.estimate.model import LineItem, TierPool
from stackweight.estimate.settle import cost_range
from stackweight.pricing.matcher import tiered_cost
from stackweight.pricing.source import PricePoint

D = Decimal
SERVICE = "AWSDataTransfer"
ATTRS = {"transferType": "AWS Outbound", "usagetype": "APS3-DataTransfer-Out-Bytes"}


def tiers(
    sku: str = "EGRESS-APS3",
    bands: tuple[tuple[str, str | None, str], ...] = (("0", "10", "1"), ("10", None, "0.5")),
    attributes: dict[str, str] | None = None,
) -> list[PricePoint]:
    return [
        PricePoint(
            sku=sku,
            usd_per_unit=D(price),
            unit="GB",
            tier_start=D(start),
            tier_end=None if end is None else D(end),
            attributes=attributes or ATTRS,
            snapshot_id="snap-1",
        )
        for start, end, price in bands
    ]


def line(
    address: str,
    quantity: str,
    points: list[PricePoint] | None = None,
    *,
    region: str = "ap-south-1",
    component: str = "data_out",
    unit: str = "GB",
    scalable: bool = True,
    category: Category = "hidden",
) -> PricedComponent:
    points = points or tiers()
    q = D(quantity)
    cost = tiered_cost(q, points)
    item = LineItem(
        address=address,
        component_id=component,
        category=category,
        quantity=q,
        unit=unit,
        unit_price_usd=cost / q if q else points[0].usd_per_unit,
        monthly_usd=cost,
        priced=True,
        price_skus=[points[0].sku],
        snapshot_id="snap-1",
    )
    return PricedComponent(item, "aws", SERVICE, region=region, tiers=points, scalable=scalable)


def allowance(
    amount: str = "5",
    scope: str = "account",
    filters: dict[str, str] | None = None,
    unit: str = "GB",
    id: str = "internet_egress",
) -> tuple[str, FreeAllowance]:
    return (
        "aws",
        FreeAllowance.model_validate(
            {
                "id": id,
                "label": f"{amount} GB data out",
                "service": SERVICE,
                "filters": filters if filters is not None else {"transferType": "AWS Outbound"},
                "unit": unit,
                "amount": amount,
                "scope": scope,
                "source": "https://aws.amazon.com/ec2/pricing/on-demand/",
                "checked": date(2026, 12, 23),
            }
        ),
    )


def total(components: list[PricedComponent]) -> Decimal:
    return compute_totals(components).total_usd


def free_lines(components: list[PricedComponent]) -> list[LineItem]:
    return [pc.item for pc in components if pc.item.component_id == FREE_ALLOWANCE_ID]


# --- Account-wide tiers ---------------------------------------------------------------------


def test_two_lines_across_a_tier_boundary_are_priced_like_one() -> None:
    a, b = line("aws_instance.a", "6"), line("aws_instance.b", "8")
    out = AccountPricing([a, b], []).settled(apply_allowances=True)
    single = line("aws_instance.ab", "14")
    assert total(out) == single.item.monthly_usd == D(12)  # 10 x 1 + 4 x 0.5
    assert a.item.monthly_usd is not None and b.item.monthly_usd is not None
    assert a.item.monthly_usd + b.item.monthly_usd == D(14)  # each on its own: first tier
    pa, pb = out[0].item, out[1].item
    assert pa.monthly_usd == D(12) * 6 / 14
    assert pb.unit_price_usd == D(12) / 14
    assert pa.tier_pool == pb.tier_pool == TierPool(quantity=D(14), lines=2)


def test_lines_inside_the_first_tier_are_left_as_they_are() -> None:
    a, b = line("aws_instance.a", "3"), line("aws_instance.b", "4")
    out = AccountPricing([a, b], []).settled(apply_allowances=True)
    assert [pc.item for pc in out] == [a.item, b.item]


def test_different_prices_and_regions_are_tiered_apart() -> None:
    a = line("aws_instance.a", "8")
    b = line("aws_instance.b", "8", tiers(sku="EGRESS-USE1"), region="us-east-1")
    c = line("aws_instance.c", "8", component="other", unit="GB-month")
    out = AccountPricing([a, b, c], []).settled(apply_allowances=True)
    assert [pc.item for pc in out] == [a.item, b.item, c.item]


def test_unpriced_and_adjustment_lines_are_not_pooled() -> None:
    a = line("aws_instance.a", "8")
    unpriced = PricedComponent(
        a.item.model_copy(update={"priced": False, "monthly_usd": None}), "aws", SERVICE
    )
    out = AccountPricing([a, unpriced], [allowance()]).settled(apply_allowances=False)
    assert out[:2] == [a, unpriced]


def test_a_pool_past_its_last_tier_keeps_its_own_costs() -> None:
    closed = tiers(bands=(("0", "10", "1"),))
    a, b = line("aws_instance.a", "6", closed), line("aws_instance.b", "8", closed)
    out = AccountPricing([a, b], [allowance()]).settled(apply_allowances=True)
    assert [pc.item for pc in out] == [a.item, b.item]


# --- Free allowances -------------------------------------------------------------------------


def test_allowance_is_one_negative_line_with_a_label() -> None:
    a = line("aws_instance.a", "3")
    out = AccountPricing([a], [allowance("5")]).settled(apply_allowances=True)
    (free,) = free_lines(out)
    assert free.address == "adjustment.aws"
    assert free.category == "hidden"  # that of the charge it takes off
    assert free.quantity == D(3)  # covers no more than is used
    assert free.monthly_usd == D(-3)
    assert free.unit == "GB"
    assert free.rule_id == "aws.free.internet_egress"
    assert free.label == "AWS free allowance: 5 GB data out"
    assert free.price_skus == ["EGRESS-APS3"]
    assert total(out) == D(0)


@pytest.mark.parametrize("scope", ["account", "resource"])
def test_an_allowance_is_taken_off_the_categories_it_covers(scope: str) -> None:
    a = line("aws_instance.a", "2", category="usage")
    b = line("aws_nat_gateway.b", "7", category="hidden")
    out = AccountPricing([a, b], [allowance("6", scope)]).settled(apply_allowances=True)
    totals = compute_totals(out)
    assert all(amount >= 0 for amount in totals.by_category.values())
    assert sum(totals.by_category.values()) == totals.total_usd
    free = free_lines(out)
    assert {i.category for i in free} == {"usage", "hidden"}
    assert sum(i.quantity or 0 for i in free) == (6 if scope == "account" else 8)


def test_no_category_goes_below_zero_when_only_hidden_charges_are_free() -> None:
    a = line("aws_nat_gateway.a", "3")
    out = AccountPricing([a], [allowance("5")]).settled(apply_allowances=True)
    assert compute_totals(out).by_category == {"hidden": D(0)}


def test_allowance_applies_once_per_account_across_lines_and_regions() -> None:
    a = line("aws_instance.a", "4")
    b = line("aws_instance.b", "6")
    c = line("aws_instance.c", "10", tiers(sku="EGRESS-USE1"), region="us-east-1")
    out = AccountPricing([a, b, c], [allowance("5")]).settled(apply_allowances=True)
    (free,) = free_lines(out)
    assert free.quantity == D(5)
    # 10 GB in each region, shared in proportion: 2.5 GB free in each, all in the first tier.
    assert free.monthly_usd == D(-5)
    assert total(out) == D(20) - 5


def test_region_scope_applies_once_per_region() -> None:
    a = line("aws_instance.a", "4")
    b = line("aws_instance.b", "6")
    c = line("aws_instance.c", "10", tiers(sku="EGRESS-USE1"), region="us-east-1")
    out = AccountPricing([a, b, c], [allowance("5", "region")]).settled(apply_allowances=True)
    (free,) = free_lines(out)
    assert free.quantity == D(10)
    assert free.monthly_usd == D(-10)


def test_resource_scope_applies_once_per_resource() -> None:
    a = line("aws_instance.a", "4")
    a2 = line("aws_instance.a", "4", component="data_out_2")
    b = line("aws_instance.b", "6")
    out = AccountPricing([a, a2, b], [allowance("5", "resource")]).settled(apply_allowances=True)
    (free,) = free_lines(out)
    assert free.quantity == D(10)  # 5 of a's 8 GB and 5 of b's 6 GB


def test_allowance_takes_the_first_units_and_paid_tiers_start_after_it() -> None:
    a = line("aws_instance.a", "14")  # 10 x 1 + 4 x 0.5 = 12
    out = AccountPricing([a], [allowance("5")]).settled(apply_allowances=True)
    (free,) = free_lines(out)
    # The 9 paid GB are priced from the first tier: 9 x 1.
    assert free.monthly_usd == D(-3)
    assert total(out) == D(9)


def test_allowance_and_pooled_tiers_together() -> None:
    a, b = line("aws_instance.a", "6"), line("aws_instance.b", "8")
    out = AccountPricing([a, b], [allowance("5")]).settled(apply_allowances=True)
    assert total(out) == tiered_cost(D(9), tiers())


def test_switching_allowances_off_leaves_no_line() -> None:
    a = line("aws_instance.a", "14")
    out = AccountPricing([a], [allowance("5")]).settled(apply_allowances=False)
    assert free_lines(out) == []
    assert total(out) == D(12)


def test_allowance_that_does_not_match_does_nothing() -> None:
    a = line("aws_instance.a", "14")
    for other in (
        allowance(filters={"transferType": "IntraRegion"}),
        allowance(unit="request"),
    ):
        out = AccountPricing([a], [other]).settled(apply_allowances=True)
        assert free_lines(out) == []


def test_a_free_first_tier_in_the_price_list_is_replaced_by_the_allowance() -> None:
    # Azure style: the first 5 GB are a free tier of the meter, in every region.
    listed = (("0", "5", "0"), ("5", "15", "1"), ("15", None, "0.5"))
    a = line("vm.a", "8", tiers(bands=listed))
    b = line("vm.b", "8", tiers(sku="EGRESS-USE1", bands=listed), region="us-east-1")
    # On its own each line has its own free 5 GB: 3 + 3.
    assert a.item.monthly_usd == b.item.monthly_usd == D(3)
    on = AccountPricing([a, b], [allowance("5")]).settled(apply_allowances=True)
    # The lines show the price before the allowance, and the allowance counts once.
    assert on[0].item.monthly_usd == on[1].item.monthly_usd == D(8)
    assert free_lines(on)[0].monthly_usd == D(-5)
    assert total(on) == D(11)
    off = AccountPricing([a, b], [allowance("5")]).settled(apply_allowances=False)
    assert total(off) == D(16)


def test_one_region_with_a_listed_free_tier_matches_the_price_list() -> None:
    listed = (("0", "5", "0"), ("5", "15", "1"), ("15", None, "0.5"))
    a = line("vm.a", "20", tiers(bands=listed))
    on = AccountPricing([a], [allowance("5")]).settled(apply_allowances=True)
    assert total(on) == a.item.monthly_usd == D("12.5")


def test_label_names_the_provider() -> None:
    _, free = allowance()
    assert allowance_label("gcp", free).startswith("Google Cloud free allowance: ")


# --- The cost range ---------------------------------------------------------------------------


def test_range_settles_pools_and_allowances_at_the_scaled_quantities() -> None:
    a, b = line("aws_instance.a", "6"), line("aws_instance.b", "8")
    fixed = line("aws_instance.c", "1", tiers(sku="HOURS", attributes={"x": "y"}), scalable=False)
    allowances = [allowance("5")]
    settled = AccountPricing([a, b, fixed], allowances).settled(apply_allowances=True)
    adjustments = PricingAdjustments(range_low=0.5, range_high=2.0)
    low, high = cost_range(settled, adjustments, allowances) or (D(0), D(0))
    assert low == tiered_cost(D(7) - 5, tiers()) + 1  # 7 GB, 5 free, plus the fixed line
    assert high == tiered_cost(D(28) - 5, tiers()) + 1
    off = adjustments.model_copy(update={"free_allowances": False})
    assert cost_range(settled, off, allowances) == (tiered_cost(D(7), tiers()) + 1, D(19) + 1)


def test_range_is_none_when_a_scaled_pool_runs_past_its_last_tier() -> None:
    closed = tiers(bands=(("0", "20", "1"),))
    a = line("aws_instance.a", "15", closed)
    adjustments = PricingAdjustments(range_high=2.0)
    assert cost_range([a], adjustments, []) is None


@pytest.mark.parametrize("apply", [True, False])
def test_range_at_factor_one_equals_the_total(apply: bool) -> None:
    listed = (("0", "5", "0"), ("5", "15", "1"), ("15", None, "0.5"))
    parts = [
        line("vm.a", "8", tiers(bands=listed)),
        line("vm.b", "12", tiers(bands=listed)),
        line("vm.c", "3"),
    ]
    allowances = [allowance("5")]
    settled = AccountPricing(parts, allowances).settled(apply_allowances=apply)
    adjustments = PricingAdjustments(range_low=1.0, range_high=1.0, free_allowances=apply)
    assert cost_range(settled, adjustments, allowances) == (total(settled), total(settled))


def test_an_allowance_that_must_be_switched_on_and_one_by_the_hour() -> None:
    always = allowance(id="always")
    provider, base = allowance(amount="10", id="opt_in")
    switched = base.model_copy(
        update={
            "per_hour": True,
            "enabled_by": AllowanceSwitch(
                type="azurerm_cosmosdb_account", attributes=["free_tier_enabled"]
            ),
        }
    )
    offered = [always, (provider, switched)]
    off = resource("azurerm_cosmosdb_account.a", attrs={"free_tier_enabled": False})
    on = resource("azurerm_cosmosdb_account.b", attrs={"free_tier_enabled": True})
    assert [a.id for _, a in allowances_for(offered, [off], 730)] == ["always"]
    found = allowances_for(offered, [off, on], 720)
    assert [(a.id, a.amount) for _, a in found] == [("always", Decimal(5)), ("opt_in", 7200)]
