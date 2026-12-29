"""What must hold for any stack and any usage, whatever the prices are.

The stacks are those of the published examples, so every price tier and free allowance the
extracts hold is crossed on the way up.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Final

import pytest
from support.realism import Case, dollars, estimate, read_cases

CASES: Final = [case for name in ("aws", "azure", "gcp") for case in read_cases(name)]
WITH_USAGE: Final = [
    case for case in CASES if any(v for figures in case.usage.values() for v in figures.values())
]
NOT_DOUBLED: Final = {"avg_duration_ms", "memory_gib"}
"""Figures about one call: two resources that share the work have the same."""
HAS_A_MINIMUM: Final = (
    *("aws_lb.", "aws_elb.", "azurerm_application_gateway."),
    *("azurerm_data_protection_backup_instance_", "azurerm_backup_protected_file_share."),
    "azurerm_storage_sync.",
    "google_dataflow_flex_template_job.",  # each job has its own share of cheaper shuffling
    "google_vector_search_index",
)
"""Types that bill each resource at least so much, by steps of its size, or not at first."""
SPLITTABLE: Final = [
    case
    for case in WITH_USAGE
    if len(case.stack) == 1 and not next(iter(case.stack)).startswith(HAS_A_MINIMUM)
]
MULTIPLIERS: Final = (0, 0.5, 1, 1.01, 3, 10, 250, 4000)


def _scaled(case: Case, factor: float) -> dict[str, dict[str, float]]:
    return {
        address: {k: v if k in NOT_DOUBLED else v * factor for k, v in figures.items()}
        for address, figures in case.usage.items()
    }


def _total(case: Case, usage: dict[str, dict[str, float]], **settings: Any) -> Decimal:
    est = estimate(case.stack, usage, region=case.region, **{**case.adjustments, **settings})
    assert all(item.priced for item in est.line_items)
    return est.totals.total_usd


@pytest.mark.parametrize("case", WITH_USAGE, ids=lambda case: case.id)
def test_more_usage_never_costs_less(case: Case) -> None:
    """Every provider's tiers are graduated: a cheaper tier is for the units inside it only.

    One price table does drop: Cloud NAT asks 0.0448 dollars an hour for 32 machines and a flat
    0.044 for 33. ``test_the_one_price_that_drops`` holds it, and the machines stay as they are
    here.
    """
    machines = {a: v["vm_count"] for a, v in case.usage.items() if "vm_count" in v}
    totals = []
    for factor in MULTIPLIERS:
        usage = _scaled(case, factor)
        for address, count in machines.items():
            usage[address]["vm_count"] = count
        totals.append(_total(case, usage))
    assert totals == sorted(totals)


def test_the_one_price_that_drops() -> None:
    def gateway(machines: int) -> Decimal:
        usage = {
            "google_compute_router_nat.n": {"vm_count": machines, "bytes_processed_per_month": 0}
        }
        est = estimate({"google_compute_router_nat.n": {}}, usage, month_hours=1)
        return dollars(est.line_items, ["gateway_uptime"])

    assert gateway(32) == Decimal("0.0448")
    assert abs(gateway(33) - Decimal("0.044")) < Decimal("1e-12")
    assert gateway(500) == gateway(33)


@pytest.mark.parametrize("case", SPLITTABLE, ids=lambda case: case.id)
def test_two_resources_that_share_the_work_cost_the_same_per_unit(case: Case) -> None:
    """Tiers and free allowances are the account's, so sharing the work changes no unit price."""
    ((address, attributes),) = case.stack.items()
    halves = {f"{address}_{n}": attributes for n in ("a", "b")}
    half = _scaled(case, 0.5).get(address, {})
    whole = estimate(case.stack, case.usage, region=case.region, **case.adjustments)
    split = estimate(halves, {a: half for a in halves}, region=case.region, **case.adjustments)
    usage_of_whole = [i for i in whole.line_items if i.category != "fixed"]
    usage_of_split = [i for i in split.line_items if i.category != "fixed"]
    apart = dollars(usage_of_whole) - dollars(usage_of_split)
    assert abs(apart) < Decimal("1e-6")


@pytest.mark.parametrize("case", CASES[::4], ids=lambda case: case.id)
def test_the_total_is_the_sum_of_lines_that_nobody_rounded(case: Case) -> None:
    rate = Decimal("88.4271")
    display = {"code": "INR", "usd_rate": rate, "rate_date": date(2026, 12, 24)}
    est = estimate(
        case.stack, case.usage, region=case.region, **{**case.adjustments, "display": display}
    )
    items = est.line_items
    assert est.totals.total_usd == dollars(items)
    for item in items:
        if item.priced and item.quantity:
            assert item.monthly_usd is not None
            assert item.unit_price_usd is not None
            apart = item.quantity * item.unit_price_usd - item.monthly_usd
            assert abs(apart) < Decimal("1e-9")
    assert est.display is not None
    assert est.display.total == est.totals.total_usd * rate


@pytest.mark.parametrize("hours", [1, 360, 672, 744])
def test_only_what_is_billed_by_the_hour_follows_the_hours_of_the_month(hours: int) -> None:
    stack = {
        "aws_instance.web": {
            "instance_type": "m5.large",
            "root_block_device": [{"volume_type": "gp3", "volume_size": 30}],
        }
    }
    est = estimate(stack, month_hours=hours)
    assert dollars(est.line_items, ["instance_hours"]) == hours * Decimal("0.096")
    assert dollars(est.line_items, ["root_volume_storage"]) == Decimal("2.40")


def test_a_credit_pays_what_is_left_after_discounts_and_no_more() -> None:
    stack = {"aws_kms_key.k": {}, "aws_eip.a": {}}
    usage = {"aws_kms_key.k": {"requests_per_month": 0}}
    full = estimate(stack, usage).totals.total_usd
    assert full == Decimal("4.65")
    half = estimate(stack, usage, discount_pct={"aws": 50}, credits_usd={"aws": 2})
    assert half.totals.total_usd == full / 2 - 2
    assert half.range_usd == (full / 2 - 2, full / 2 - 2)
    covered = estimate(stack, usage, credits_usd={"aws": 200, "gcp": 50})
    assert covered.totals.total_usd == 0
    assert [i.label for i in covered.line_items if i.component_id == "adjustment:credit"] == [
        "AWS credit"
    ]
