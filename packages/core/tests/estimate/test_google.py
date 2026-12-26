"""Google Cloud's own billing rules: bundles, sustained use discounts and commitments."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

import pytest
from support.estimating import MemoryPrices, SimpleGraph
from support.estimating import resource as described

from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import Commitment, PricingAdjustments
from stackweight.estimate.automatic import (
    AUTOMATIC_DISCOUNT_ID,
    RUNNING_SHARES,
    full_month_share,
    running_shares,
)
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
    graph = build_graph(
        ParsedStack.model_construct(resources=resources, edges=[], warnings=[]), catalog
    )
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
        (N1_LEVELS, 672, "0.30"),  # all of February
        (N1_LEVELS, 365, "0.10"),  # the page: half a month earns 10%
        (N1_LEVELS, 182, "0"),
        (N2_LEVELS, 730, "0.20"),
    ],
)
def test_the_discount_grows_with_the_hours_run(levels: list[Decimal], hours: int, off: str) -> None:
    assert full_month_share(levels, hours) == pytest.approx(D(off), abs=D("0.0005"))


def test_running_shares_follow_how_long_each_size_lasts() -> None:
    assert running_shares([4, 4, 4, 4]) == [0.25] * 4
    # Two machines all day, six more for a quarter of it: 12 of 24 machine quarters are theirs.
    assert running_shares([2, 8, 2, 2]) == pytest.approx([8 / 14, 2 / 14, 2 / 14, 2 / 14])
    # It does not matter which hour of the day is the busy one, or how many hours there are.
    assert running_shares([2, 2, 2, 8]) == running_shares([2, 8, 2, 2])
    assert running_shares([1, 1, 5]) == pytest.approx([3.75 / 7, 1.75 / 7, 0.75 / 7, 0.75 / 7])
    assert running_shares([0, 0]) == [0.25] * 4


def test_machines_that_come_for_the_busy_hours_earn_less_discount() -> None:
    # Two machines all day and four more for ten hours: 48 + 40 machine hours a day.
    counts = [6] * 10 + [2] * 14
    shares = running_shares(counts)
    group = google(
        "google_compute_instance_group_manager",
        "web",
        machine_type="n1-standard-4",
        target_size=sum(counts) / 24,
        **{RUNNING_SHARES: shares},
    )
    machine = 730 * (4 * D("0.031611") + 15 * D("0.004237"))
    # 30% off the two; the four run 10 of 24 hours: 6 at the full price and 4 at 80%.
    by_hand = -(2 * D("0.3") + 4 * D(10) / 24 * (1 - (6 + 4 * D("0.8")) / 10)) * machine
    assert total(estimate([group]), AUTOMATIC_DISCOUNT_ID) == pytest.approx(by_hand)


def test_a_shorter_month_shortens_what_is_billed_by_the_hour() -> None:
    vm = google("google_compute_instance", "vm", machine_type="e2-standard-4")
    disk = google("google_compute_disk", "disk", size=100, type="pd-ssd")
    catalog = Catalog.load_builtin()
    graph = build_graph(
        ParsedStack.model_construct(resources=[vm, disk], edges=[], warnings=[]), catalog
    )
    engine = EstimateEngine(catalog, Prices())  # type: ignore[arg-type]
    est = engine.estimate(graph, {}, PricingAdjustments(month_hours=672))
    by_id = {i.component_id: i.quantity for i in est.line_items if i.address != "adjustment.gcp"}
    assert by_id["vcpu_hours"] == 4 * 672
    assert by_id["capacity"] == 100


def _quantities(address: str, attrs: dict) -> dict[str, float]:
    """Return what the catalog's own cost model counts of a resource, by component."""
    p = MemoryPrices()
    p.specs[("gcp", "db-custom-4-15360", "us-east-1")] = InstanceSpec(
        vcpu=4, memory_gib=15, network_gbps=None, ebs_mbps=None
    )
    graph = SimpleGraph([described(address, attrs=attrs)])
    found = EstimateEngine(Catalog.load_builtin(), p).estimate(graph, {}, PricingAdjustments())
    return {i.component_id: float(i.quantity) for i in found.line_items if i.quantity is not None}


@pytest.mark.parametrize(
    ("limits", "nodes"),
    [
        ({"min_nodes": 3, "max_nodes": 9}, 3),
        ({"min_processing_units": 2000, "max_processing_units": 9000}, 2),
    ],
)
def test_an_autoscaled_spanner_instance_costs_its_least_nodes(limits: dict, nodes: float) -> None:
    attrs = {"config": "regional-x", "autoscaling_config": [{"autoscaling_limits": [limits]}]}
    found = _quantities("google_spanner_instance.main", attrs)
    assert found["compute"] == pytest.approx(730 * 3 * nodes), "three replicas each"


def test_a_read_pool_costs_each_of_its_nodes() -> None:
    settings = {"tier": "db-custom-4-15360", "disk_size": 100, "availability_type": "ZONAL",
                "disk_type": "PD_SSD"}  # fmt: skip
    attrs = {"database_version": "POSTGRES_17", "settings": [settings]}
    address = "google_sql_database_instance.readers"
    alone = _quantities(address, attrs)
    pool = _quantities(address, {**attrs, "instance_type": "READ_POOL_INSTANCE", "node_count": 3})
    scale = {"enabled": True, "min_node_count": 2, "max_node_count": 9}
    own = {**settings, "read_pool_auto_scale_config": [scale]}
    grows = _quantities(
        address, {**attrs, "instance_type": "READ_POOL_INSTANCE", "settings": [own]}
    )
    for part in ("vcpu_hours", "memory_hours", "storage"):
        assert pool[part] == pytest.approx(3 * alone[part])
        assert grows[part] == pytest.approx(2 * alone[part])
