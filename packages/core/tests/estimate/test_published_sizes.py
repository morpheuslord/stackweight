"""Spec-based components for Azure and GCP machine types read the published sizes."""

from decimal import Decimal

from support.estimating import SimpleGraph, resource

from stackweight.catalog.loader import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate, LineItem
from stackweight.pricing.snapshot_source import SnapshotPriceSource


def estimate(machine_type: str) -> Estimate:
    vm = resource(
        "google_compute_instance.web", attrs={"machine_type": machine_type}, region="us-central1"
    )
    # No price rows: the quantity is still worked out, so the spec lookup shows in it.
    engine = EstimateEngine(Catalog.load_builtin(), SnapshotPriceSource({}, []))
    return engine.estimate(SimpleGraph([vm]), {}, PricingAdjustments())


def item(est: Estimate, component_id: str) -> LineItem:
    found = [
        i
        for i in est.line_items
        if i.address == "google_compute_instance.web" and i.component_id == component_id
    ]
    assert len(found) == 1
    return found[0]


def test_gcp_machine_type_memory_comes_from_published_sizes() -> None:
    est = estimate("e2-standard-4")
    assert item(est, "memory_hours").quantity == Decimal(730 * 16)
    assert item(est, "vcpu_hours").quantity == Decimal(730 * 4)
    assert (item(est, "memory_hours").reason or "").startswith("price_not_found")


def test_unlisted_machine_type_stays_unknown() -> None:
    memory = item(estimate("e2-micro"), "memory_hours")
    assert memory.quantity is None
    assert memory.reason is not None
    assert memory.reason.startswith("unknown_input")
    assert "no published size for e2-micro" in memory.reason
