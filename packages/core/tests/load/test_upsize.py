"""Suggesting a bigger instance class. Prices and capacities are made up for tests."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal

import pytest
from support.estimating import MemoryPrices, component, cost_model, make_catalog, resource
from support.scenarios import make_stack

from stackweight.benchmarks.model import BenchmarkEntry, CapacityFigure, SourceRef
from stackweight.benchmarks.source import LayeredBenchmarks, LibraryBenchmarks
from stackweight.load.capacity import Utilisation
from stackweight.load.definitions import compile_definitions
from stackweight.load.operations import Dimension
from stackweight.load.routing import DemandFigure
from stackweight.load.upsize import (
    ClassSuggestion,
    benchmark_classes,
    class_attribute,
    class_family,
    class_rank,
    listed_classes,
    suggest_class,
)
from stackweight.models.resource import Resource
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario, ScenarioError

SOURCE = SourceRef(title="fixture run", url="https://example.com/run", retrieved=date(2026, 12, 1))
WRITES = Dimension.DB_WRITE_PER_S


def entry(instance_class: str, capacity: float, dimension: Dimension = WRITES) -> BenchmarkEntry:
    return BenchmarkEntry(
        id=f"fixture.{instance_class}.{dimension.value}",
        match={"provider": "aws", "type": "aws_db_instance", "instance_class": instance_class},
        dimension=dimension,
        capacity=capacity,
        unit="ops/s",
        method="measured_public",
        source=SOURCE,
    )


def db(instance_class: str = "db.t9.medium") -> Resource:
    return resource("aws_db_instance.main", attrs={"instance_class": instance_class})


def util(peak: float, capacity: float | None, dimension: str = WRITES.value) -> Utilisation:
    figure = (
        CapacityFigure(
            value=capacity,
            entry_id="fixture.current",
            method="measured_public",
            source=SOURCE,
            unit="ops/s",
            scope="per_resource",
        )
        if capacity is not None
        else None
    )
    ratio = peak / capacity if capacity else None
    return Utilisation(
        address="aws_db_instance.main",
        dimension=dimension,
        demand=DemandFigure(per_s_avg=peak / 2, per_s_peak=peak, trace_id="t", by_action={}),
        capacity=figure,
        util_avg=ratio / 2 if ratio is not None else None,
        util_peak=ratio,
        band="high" if capacity else "not_assessable",
    )


HOURLY = {
    "db.t9.medium": Decimal("0.10"),
    "db.t9.large": Decimal("0.20"),
    "db.t9.xlarge": Decimal("0.40"),
    "db.r9.large": Decimal("0.25"),
    "db.r9.xlarge": Decimal("0.50"),
}


def price_of(r: Resource) -> tuple[Decimal | None, str | None]:
    found = class_attribute(r)
    hourly = HOURLY.get(found[1]) if found else None
    if hourly is None:
        return None, "price_not_found: no price row"
    return hourly * 730, None


def suggest(
    entries: list[BenchmarkEntry],
    listed: list[str] | None = None,
    *,
    peak: float = 900.0,
    capacity: float | None = 450.0,
    resource_: Resource | None = None,
    pricing: object = price_of,
) -> ClassSuggestion:
    return suggest_class(
        resource_ or db(),
        "us-east-1",
        [util(peak, capacity)],
        listed or [],
        LibraryBenchmarks(entries),
        MemoryPrices(),
        pricing,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    ("provider", "name", "family", "rank"),
    [
        ("aws", "db.r6g.large", "db.r6g", 4.0),
        ("aws", "db.r6g.2xlarge", "db.r6g", 6.0),
        ("aws", "t3.micro", "t3", 1.0),
        ("aws", "m7i.metal", "m7i", 1e6),
        ("gcp", "n2-standard-4", "n2-standard", 4.0),
        ("azure", "Standard_D4s_v5", "standard_d*s_v5", 4.0),
        ("aws", "plain", "plain", None),
    ],
)
def test_family_and_rank(provider: str, name: str, family: str, rank: float | None) -> None:
    assert class_family(provider, name) == family
    assert class_rank(provider, name) == rank


def test_sizes_order_within_a_family() -> None:
    names = ["db.r6g.4xlarge", "db.r6g.large", "db.r6g.xlarge", "db.r6g.2xlarge"]
    ranked = sorted(names, key=lambda n: class_rank("aws", n) or 0)
    assert ranked == ["db.r6g.large", "db.r6g.xlarge", "db.r6g.2xlarge", "db.r6g.4xlarge"]


def test_class_attribute_reads_the_first_known_name() -> None:
    assert class_attribute(db()) == ("instance_class", "db.t9.medium")
    vm = resource("aws_instance.api", attrs={"instance_type": "t3.large"})
    assert class_attribute(vm) == ("instance_type", "t3.large")
    assert class_attribute(resource("aws_s3_bucket.media")) is None


def test_benchmark_classes_match_type_and_dimension() -> None:
    entries = [
        entry("db.r9.large", 2000),
        entry("db.r9.xlarge", 4000, Dimension.DB_READ_PER_S),
        BenchmarkEntry(
            id="other.type",
            match={"provider": "aws", "type": "aws_rds_cluster", "instance_class": "db.x9.large"},
            dimension=WRITES,
            capacity=10,
            unit="ops/s",
            method="measured_public",
            source=SOURCE,
        ),
    ]
    assert benchmark_classes(entries, db(), "instance_class", WRITES.value) == ["db.r9.large"]


def test_suggests_the_cheapest_class_under_the_target() -> None:
    s = suggest([entry("db.r9.large", 1500), entry("db.r9.xlarge", 3000)])
    assert s.dimension == WRITES.value and s.current_class == "db.t9.medium"
    assert s.current_util_peak == pytest.approx(2.0)
    assert s.suggested is not None
    assert s.suggested.instance_class == "db.r9.large"
    assert s.suggested.util_peak == pytest.approx(0.6)
    assert s.suggested.band == "mid"
    assert s.suggested.meets_target
    assert s.suggested.monthly_usd == Decimal("0.25") * 730
    assert s.suggested.delta_usd == (Decimal("0.25") - Decimal("0.10")) * 730
    assert [o.instance_class for o in s.options] == ["db.r9.large", "db.r9.xlarge"]
    assert s.reason is None


def test_skips_classes_that_do_not_meet_the_target() -> None:
    s = suggest([entry("db.r9.large", 1000), entry("db.r9.xlarge", 3000)])
    assert s.suggested is not None and s.suggested.instance_class == "db.r9.xlarge"
    large = s.options[0]
    assert large.instance_class == "db.r9.large" and not large.meets_target
    assert large.util_peak == pytest.approx(0.9)


def test_smaller_or_equal_classes_are_left_out() -> None:
    s = suggest([entry("db.t9.micro", 200), entry("db.t9.small", 450), entry("db.r9.large", 2000)])
    assert [o.instance_class for o in s.options] == ["db.r9.large"]


def test_unknown_capacity_is_said_not_guessed() -> None:
    s = suggest([], listed=["db.t9.large", "db.t9.xlarge", "db.t9.small", "db.m9.large"])
    assert s.suggested is None
    assert [o.instance_class for o in s.options] == ["db.t9.large", "db.t9.xlarge"]
    assert all(o.capacity is None and o.util_peak is None for o in s.options)
    assert all(o.band == "not_assessable" and not o.meets_target for o in s.options)
    assert s.options[0].reason is not None
    assert s.options[0].reason.startswith("capacity unknown: no benchmark")
    assert s.reason == (
        "No benchmark or published size gives the db_write_per_s capacity of a bigger "
        "instance_class, so none is suggested."
    )


def test_unknown_price_is_none_never_zero() -> None:
    s = suggest([entry("db.z9.large", 3000)])
    assert s.suggested is not None and s.suggested.instance_class == "db.z9.large"
    assert s.suggested.monthly_usd is None and s.suggested.delta_usd is None
    assert s.suggested.reason == "price unknown: price_not_found: no price row"


def test_unknown_current_price_gives_no_delta() -> None:
    def priced_only_candidates(r: Resource) -> tuple[Decimal | None, str | None]:
        found = class_attribute(r)
        return (None, "unpriced") if found and found[1] == "db.t9.medium" else price_of(r)

    s = suggest([entry("db.r9.large", 3000)], pricing=priced_only_candidates)
    assert s.current_monthly_usd is None
    assert s.suggested is not None
    assert s.suggested.monthly_usd is not None and s.suggested.delta_usd is None


def test_priced_classes_win_over_unpriced_ones() -> None:
    s = suggest([entry("db.z9.large", 2000), entry("db.r9.xlarge", 4000)])
    assert s.suggested is not None and s.suggested.instance_class == "db.r9.xlarge"


def test_none_meets_the_target() -> None:
    s = suggest([entry("db.r9.large", 1000)])
    assert s.suggested is None
    assert s.reason == (
        "No instance_class with a known capacity brings db_write_per_s under 70%; the "
        "largest, db.r9.large, reaches 90%."
    )


def test_already_under_the_target() -> None:
    s = suggest([entry("db.r9.large", 3000)], peak=300)
    assert s.suggested is None and s.options == []
    assert s.reason == (
        "Database writes per second at peak: 67% of the limit, already at or under the 70% target."
    )


def test_no_capacity_for_the_current_class() -> None:
    s = suggest([entry("db.r9.large", 3000)], capacity=None)
    assert s.suggested is None and s.dimension is None
    assert s.reason == (
        "No capacity figure applies to aws_db_instance.main, so a bigger class cannot be compared."
    )


def test_no_class_attribute() -> None:
    bucket = resource("aws_s3_bucket.media")
    s = suggest([], resource_=bucket)
    assert (
        s.attribute is None
        and s.reason == "aws_s3_bucket names no instance class, so it cannot be resized."
    )


def test_no_candidates_at_all() -> None:
    s = suggest([], listed=["db.m9.large"])
    assert s.reason == (
        "No other instance_class for aws_db_instance is in the price list or the benchmarks."
    )


def test_layered_benchmarks_list_project_and_base_entries() -> None:
    layered = LayeredBenchmarks(
        [entry("db.r9.large", 10)], LibraryBenchmarks([entry("db.r9.xlarge", 20)])
    )
    assert [e.match["instance_class"] for e in layered.entries] == ["db.r9.large", "db.r9.xlarge"]


class ListingPrices(MemoryPrices):
    """Memory prices that can also list instance types, like the server's source."""

    def attribute_values(
        self,
        provider: str,
        service: str,
        key: str,
        *,
        region: str | None,
        filters: Mapping[str, str],
        limit: int,
    ) -> list[str]:
        values = {
            point.attributes[key]
            for query, point in self.rows
            if query.provider == provider
            and query.service == service
            and (region is None or query.region == region)
            and key in point.attributes
        }
        return sorted(values)[:limit]


INSTANCE = cost_model(
    "aws_instance",
    component("hours", "730", filters={"instanceType": "${attrs.instance_type}"}, unit="Hrs"),
)
DEFINITIONS = """
version: 1
drivers:
  users: {kind: count, value: 100}
  calls_per_user: {kind: rate, value: 3, per: users, every: second}
actions:
  call:
    rate: "drivers.calls_per_user * drivers.users"
    ops: {api_request: 1}
relations:
  - op: api_request
    to: "aws_instance.web"
"""


def vm_entry(instance_type: str, capacity: float) -> BenchmarkEntry:
    return BenchmarkEntry(
        id=f"fixture.{instance_type}",
        match={"provider": "aws", "type": "aws_instance", "instance_type": instance_type},
        dimension=Dimension.API_REQUEST_PER_S,
        capacity=capacity,
        unit="ops/s",
        method="measured_public",
        source=SOURCE,
    )


def vm_prices() -> ListingPrices:
    prices = ListingPrices()
    for name, hourly in [("t9.medium", "0.05"), ("t9.large", "0.10"), ("t9.xlarge", "0.20")]:
        prices.add(name, hourly, instanceType=name)
    return prices


@pytest.fixture
def evaluator() -> Evaluator:
    benchmarks = LibraryBenchmarks([vm_entry("t9.medium", 250), vm_entry("t9.xlarge", 1000)])
    return Evaluator(make_catalog([INSTANCE]), vm_prices(), benchmarks)


def test_evaluator_suggests_from_the_scenario(evaluator: Evaluator) -> None:
    stack = make_stack([resource("aws_instance.web", attrs={"instance_type": "t9.medium"})])
    s = evaluator.suggest_class(
        stack, Scenario(name="s"), compile_definitions(DEFINITIONS), "aws_instance.web"
    )
    assert s.dimension == Dimension.API_REQUEST_PER_S.value
    assert s.current_util_peak == pytest.approx(300 / 250)
    assert s.current_monthly_usd == Decimal("0.05") * 730
    assert [o.instance_class for o in s.options] == ["t9.xlarge", "t9.large"]
    large = s.options[1]
    assert large.capacity is None and large.monthly_usd == Decimal("0.10") * 730
    assert s.suggested is not None and s.suggested.instance_class == "t9.xlarge"
    assert s.suggested.util_peak == pytest.approx(0.3)
    assert s.suggested.delta_usd == Decimal("0.15") * 730


def test_evaluator_reads_the_scenario_overrides(evaluator: Evaluator) -> None:
    stack = make_stack([resource("aws_instance.web", attrs={"instance_type": "t9.medium"})])
    scenario = Scenario(name="s", overrides={"aws_instance.web": {"instance_type": "t9.xlarge"}})
    s = evaluator.suggest_class(
        stack, scenario, compile_definitions(DEFINITIONS), "aws_instance.web"
    )
    assert s.current_class == "t9.xlarge" and s.suggested is None
    assert s.reason is not None and "already at or under" in s.reason


def test_evaluator_rejects_an_unknown_address(evaluator: Evaluator) -> None:
    stack = make_stack([resource("aws_instance.web", attrs={"instance_type": "t9.medium"})])
    with pytest.raises(ScenarioError, match=r"no resource at aws_instance\.nope"):
        evaluator.suggest_class(
            stack, Scenario(name="s"), compile_definitions(DEFINITIONS), "aws_instance.nope"
        )


def test_listed_classes_needs_a_listing_source() -> None:
    catalog = make_catalog([INSTANCE])
    vm = resource("aws_instance.web", attrs={"instance_type": "t9.medium"})
    assert listed_classes(catalog, MemoryPrices(), vm, "instance_type", "us-east-1") == []
    assert listed_classes(catalog, vm_prices(), vm, "instance_type", "us-east-1") == [
        "t9.large",
        "t9.medium",
        "t9.xlarge",
    ]
    assert listed_classes(catalog, vm_prices(), vm, "ami", "us-east-1") == []
