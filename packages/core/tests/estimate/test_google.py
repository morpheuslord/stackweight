"""Google Cloud's own billing rules: bundles, sustained use discounts and commitments."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

import pytest

from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import Commitment, PricingAdjustments
from stackweight.estimate.automatic import AUTOMATIC_DISCOUNT_ID, full_month_share
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate
from stackweight.graph import build_graph
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, Source
from stackweight.pricing.published_specs import published_spec
from stackweight.pricing.source import InstanceSpec, PricePoint, PriceQuery

D = Decimal
REGION = "us-central1"

# Prices of Iowa from https://cloud.google.com/products/compute/pricing/general-purpose and
# https://cloud.google.com/load-balancing/pricing, read 2026-12-25.
ROWS: Mapping[tuple[str, str, str], str] = {
    ("Compute Engine", "N1 Predefined Instance Core running in Americas", "OnDemand"): "0.031611",
    ("Compute Engine", "N1 Predefined Instance Ram running in Americas", "OnDemand"): "0.004237",
    ("Compute Engine", "E2 Instance Core running in Americas", "OnDemand"): "0.021811",
    ("Compute Engine", "E2 Instance Ram running in Americas", "OnDemand"): "0.002923",
    ("Compute Engine", "Commitment v1: Cpu in Americas for 1 Year", "Commit1Yr"): "0.019915",
    ("Compute Engine", "Commitment v1: Ram in Americas for 1 Year", "Commit1Yr"): "0.002669",
    ("Networking", "Cloud Load Balancer Forwarding Rule Minimum Global", "OnDemand"): "0.025",
    ("Networking", "Cloud Load Balancer Forwarding Rule Additional Global", "OnDemand"): "0.01",
}


class Prices:
    """The rows above, in the resource's region or, for load balancing, everywhere."""

    def find(self, query: PriceQuery) -> list[PricePoint]:
        place = "global" if query.service == "Networking" else REGION
        if query.region != place:
            return []
        return [
            PricePoint(
                sku=name,
                usd_per_unit=D(price),
                unit="h",
                attributes={"description": name, "usageType": usage},
                snapshot_id="s",
            )
            for (service, name, usage), price in ROWS.items()
            if service == query.service and (usage != "OnDemand") == (query.term == "reserved")
        ]

    def snapshot_id(self, provider: str) -> str:
        return f"{provider}-s"

    def instance_spec(self, provider: str, name: str, region: str) -> InstanceSpec | None:
        return published_spec(provider, name)


def google(kind: str, name: str, **attributes: object) -> Resource:
    return Resource(
        address=f"{kind}.{name}",
        provider="gcp",
        type=kind,
        name=name,
        attributes={
            k: AttrValue.model_validate({"value": v, "source": Source.CODE})
            for k, v in attributes.items()
        },
        placement=Placement(region=AttrValue(value=REGION, source=Source.CODE)),
    )


def estimate(resources: list[Resource], *commitments: Commitment) -> Estimate:
    catalog = Catalog.load_builtin()
    graph = build_graph(ParsedStack.model_construct(resources=resources, edges=[]), catalog)
    adjustments = PricingAdjustments(commitments=list(commitments), free_allowances=False)
    return EstimateEngine(catalog, Prices()).estimate(graph, {}, adjustments)  # type: ignore[arg-type]


def total(est: Estimate, component: str) -> Decimal:
    return sum((i.monthly_usd or D(0) for i in est.line_items if i.component_id == component), D(0))


@pytest.mark.parametrize(
    ("rules", "hourly"),
    [(1, "0.025"), (3, "0.025"), (5, "0.025"), (6, "0.035"), (10, "0.075")],
)
def test_five_forwarding_rules_share_one_price(rules: int, hourly: str) -> None:
    # The page's own figures: three rules still cost 0.025 an hour, ten cost 0.075.
    stack = [google("google_compute_global_forwarding_rule", f"r{i}") for i in range(rules)]
    assert total(estimate(stack), "rule_hours") == pytest.approx(D(hourly) * 730)


def test_n1_gets_the_sustained_use_discount_and_e2_does_not() -> None:
    old = google("google_compute_instance", "old", machine_type="n1-standard-4")
    new = google("google_compute_instance", "new", machine_type="e2-standard-4")
    est = estimate([old, new])
    (line,) = [i for i in est.line_items if i.component_id == AUTOMATIC_DISCOUNT_ID]
    list_price = 730 * (4 * D("0.031611") + 15 * D("0.004237"))
    assert line.monthly_usd == pytest.approx(-list_price * D("0.3"))
    assert line.address == "adjustment.gcp"
    assert line.label is not None
    assert "sustained use" in line.label


def test_a_spot_machine_gets_no_sustained_use_discount() -> None:
    spot = google(
        "google_compute_instance",
        "spot",
        machine_type="n1-standard-4",
        scheduling=[{"provisioning_model": "SPOT"}],
    )
    assert total(estimate([spot]), AUTOMATIC_DISCOUNT_ID) == 0


def test_a_commitment_is_found_under_its_own_name_and_takes_the_discounts_place() -> None:
    vm = google("google_compute_instance", "vm", machine_type="n1-standard-4")
    half = Commitment(provider="gcp", kind="reserved", coverage_pct=D(50), term_years=1)
    est = estimate([vm], half)
    saved_an_hour = 4 * (D("0.031611") - D("0.019915")) + 15 * (D("0.004237") - D("0.002669"))
    assert total(est, "adjustment:reserved") == pytest.approx(-saved_an_hour * 365)
    list_price = 730 * (4 * D("0.031611") + 15 * D("0.004237"))
    assert total(est, AUTOMATIC_DISCOUNT_ID) == pytest.approx(-list_price * D("0.15"))


def test_a_flexible_commitment_takes_the_percentage_the_person_gives() -> None:
    vm = google("google_compute_instance", "vm", machine_type="e2-standard-4")
    rule = google("google_compute_global_forwarding_rule", "r")
    plan = Commitment(
        provider="gcp",
        kind="savings_plan",
        coverage_pct=D(100),
        term_years=1,
        discount_pct=D(28),
    )
    est = estimate([vm, rule], plan)
    machine = 730 * (4 * D("0.021811") + 16 * D("0.002923"))
    assert total(est, "adjustment:savings_plan") == pytest.approx(-machine * D("0.28"))


N1_LEVELS = [D(100), D(80), D(60), D(40)]
N2_LEVELS = [D(100), D("86.78"), D("73.3"), D(60)]


@pytest.mark.parametrize(
    ("levels", "hours", "off"),
    [
        (N1_LEVELS, 730, "0.30"),
        (N1_LEVELS, 744, "0.30"),
        (N1_LEVELS, 365, "0.10"),  # the page: half a month earns 10%
        (N1_LEVELS, 182, "0"),
        (N2_LEVELS, 730, "0.20"),
    ],
)
def test_the_discount_grows_with_the_hours_run(levels: list[Decimal], hours: int, off: str) -> None:
    assert full_month_share(levels, hours) == pytest.approx(D(off), abs=D("0.0005"))


def test_a_shorter_month_shortens_what_is_billed_by_the_hour() -> None:
    vm = google("google_compute_instance", "vm", machine_type="e2-standard-4")
    disk = google("google_compute_disk", "disk", size=100, type="pd-ssd")
    catalog = Catalog.load_builtin()
    graph = build_graph(ParsedStack.model_construct(resources=[vm, disk], edges=[]), catalog)
    engine = EstimateEngine(catalog, Prices())  # type: ignore[arg-type]
    est = engine.estimate(graph, {}, PricingAdjustments(month_hours=672))
    by_id = {i.component_id: i.quantity for i in est.line_items if i.address != "adjustment.gcp"}
    assert by_id["vcpu_hours"] == 4 * 672
    assert by_id["capacity"] == 100
