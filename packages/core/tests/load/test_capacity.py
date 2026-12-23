from __future__ import annotations

from datetime import date

import pytest
from support.estimating import MemoryPrices
from support.loading import evaluate_utils

from stackweight.benchmarks.model import BenchmarkEntry, CapacityFigure, SourceRef
from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.graph.build import StackGraph
from stackweight.load.capacity import Utilisation, band_of, utilisation
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.operations import Dimension
from stackweight.load.routing import DemandFigure, RoutingResult
from stackweight.load.trace import TraceStore
from stackweight.models.resource import Resource
from stackweight.pricing.source import InstanceSpec

SOURCE = SourceRef(
    title="fixture-only", url="https://example.com/fixture", retrieved=date(2026, 1, 1)
)


def entry(
    id_: str, type_: str, dimension: str, capacity: float, unit: str = "ops/s"
) -> BenchmarkEntry:
    return BenchmarkEntry(
        id=id_,
        match={"provider": "aws", "type": type_},
        dimension=Dimension(dimension),
        capacity=capacity,
        unit=unit,
        method="measured_public",
        source=SOURCE,
    )


def by_pair(utils: list[Utilisation]) -> dict[tuple[str, str], Utilisation]:
    return {(u.address, u.dimension): u for u in utils}


@pytest.fixture(scope="module")
def utils(
    dating_defs: CompiledDefinitions,
    stack_graph: StackGraph,
    fixture_benchmarks: LibraryBenchmarks,
    spec_prices: MemoryPrices,
) -> dict[tuple[str, str], Utilisation]:
    return by_pair(evaluate_utils(dating_defs, stack_graph, fixture_benchmarks, spec_prices))


def test_util_is_demand_over_capacity(utils: dict[tuple[str, str], Utilisation]) -> None:
    u = utils[("aws_db_instance.main", Dimension.DB_WRITE_PER_S)]
    assert u.capacity is not None
    assert u.capacity.entry_id == "fixture-only.aws.db.writes.t3-medium-newer"
    assert u.util_avg == pytest.approx(2500 / 450)
    assert u.util_peak == pytest.approx(2500 * 3 / 450)
    assert u.band == "high"
    assert u.reason is None


def test_missing_benchmark_not_assessable(utils: dict[tuple[str, str], Utilisation]) -> None:
    u = utils[("aws_lb.api", Dimension.API_REQUEST_PER_S)]
    assert u.band == "not_assessable"
    assert not u.assessable
    assert u.capacity is None and u.util_peak is None and u.util_avg is None
    assert u.reason == "not assessable: no benchmark for aws_lb on api_request_per_s"


def test_formula_capacity_uses_instance_size(utils: dict[tuple[str, str], Utilisation]) -> None:
    u = utils[("aws_instance.api[0]", Dimension.CPU_MS_PER_S)]
    assert u.capacity is not None
    assert u.capacity.value == pytest.approx(2 * 1000 * 0.8)
    assert u.util_avg == pytest.approx(500 * 40 / 3 / 1600)


def test_formula_without_instance_size_not_assessable(
    dating_defs: CompiledDefinitions, stack_graph: StackGraph, fixture_benchmarks: LibraryBenchmarks
) -> None:
    found = by_pair(evaluate_utils(dating_defs, stack_graph, fixture_benchmarks, MemoryPrices()))
    u = found[("aws_instance.api[0]", Dimension.CPU_MS_PER_S)]
    assert u.band == "not_assessable"
    assert "no instance specification" in (u.reason or "")


def test_storage_growth_not_assessable(utils: dict[tuple[str, str], Utilisation]) -> None:
    u = utils[("aws_db_instance.main", Dimension.STORAGE_BYTES)]
    assert u.band == "not_assessable"
    assert "storage growth" in (u.reason or "")


def test_unit_mismatch_not_assessable(
    dating_defs: CompiledDefinitions, stack_graph: StackGraph
) -> None:
    lib = LibraryBenchmarks(
        [entry("fixture-only.s3", "aws_s3_bucket", "object_put_per_s", 1, "req/min")]
    )
    found = by_pair(evaluate_utils(dating_defs, stack_graph, lib, MemoryPrices()))
    u = found[("aws_s3_bucket.media", Dimension.OBJECT_PUT_PER_S)]
    assert u.band == "not_assessable"
    assert "req/min" in (u.reason or "")


class _CapacityOnly:
    """A benchmark source with no ``lookup``; gives one figure for every pair."""

    def __init__(self, value: float) -> None:
        self.value = value

    def capacity(
        self, resource: Resource, dimension: Dimension, spec: InstanceSpec | None
    ) -> CapacityFigure | None:
        if resource.type != "aws_s3_bucket":
            return None
        return CapacityFigure(
            value=self.value,
            entry_id="fixture-only.any",
            method="measured_public",
            source=SOURCE,
            unit="ops/s",
            scope="per_resource",
        )


def test_source_without_lookup(dating_defs: CompiledDefinitions, stack_graph: StackGraph) -> None:
    found = by_pair(evaluate_utils(dating_defs, stack_graph, _CapacityOnly(1000), MemoryPrices()))
    assert found[("aws_s3_bucket.media", Dimension.OBJECT_PUT_PER_S)].util_avg == pytest.approx(0.5)
    lb = found[("aws_lb.api", Dimension.API_REQUEST_PER_S)]
    assert lb.reason == "not assessable: no benchmark for aws_lb on api_request_per_s"


def test_unbounded_utilisation_is_none_and_high(
    dating_defs: CompiledDefinitions, stack_graph: StackGraph
) -> None:
    found = by_pair(evaluate_utils(dating_defs, stack_graph, _CapacityOnly(1e-307), MemoryPrices()))
    u = found[("aws_s3_bucket.media", Dimension.OBJECT_PUT_PER_S)]
    assert u.util_peak is None and u.util_avg is None
    assert u.band == "high"
    assert u.reason == "utilisation is unbounded"
    assert u.assessable


def test_custom_dimension_and_missing_resource_not_assessable(stack_graph: StackGraph) -> None:
    figure = DemandFigure(per_s_avg=1, per_s_peak=2, trace_id="n1", by_action={"a": 1})
    routed = RoutingResult(
        demand={
            ("aws_lb.api", "custom:thing_per_s"): figure,
            ("aws_lb.gone", Dimension.API_REQUEST_PER_S.value): figure,
        },
        op_rates={},
        flows=[],
        unserved=[],
        edges=[],
    )
    found = utilisation(routed, stack_graph, LibraryBenchmarks([]), MemoryPrices(), TraceStore())
    reasons = sorted(u.reason or "" for u in found)
    assert reasons == [
        "not assessable: aws_lb.gone is not in the graph",
        "not assessable: no benchmarks for the custom dimension custom:thing_per_s",
    ]


def test_trace_links_utilisation_to_demand_and_benchmark(
    dating_defs: CompiledDefinitions,
    stack_graph: StackGraph,
    fixture_benchmarks: LibraryBenchmarks,
    spec_prices: MemoryPrices,
) -> None:
    trace = TraceStore()
    from stackweight.load.drivers import LoadInputs, action_rates, resolve_drivers
    from stackweight.load.routing import Router

    rates = action_rates(dating_defs, resolve_drivers(dating_defs, LoadInputs(), trace), trace)
    routed = Router().route(dating_defs, rates, stack_graph, frozenset(), 3, trace)
    found = by_pair(utilisation(routed, stack_graph, fixture_benchmarks, spec_prices, trace))
    u = found[("aws_db_instance.main", Dimension.DB_WRITE_PER_S)]
    assert u.trace_id is not None
    node = trace.get(u.trace_id)
    demand_node, cap_node = node.children
    assert demand_node == u.demand.trace_id
    assert trace.get(cap_node).ref == "fixture-only.aws.db.writes.t3-medium-newer"


@pytest.mark.parametrize(
    ("value", "band"),
    [(0.0, "low"), (0.5999, "low"), (0.6, "mid"), (0.9, "mid"), (0.9001, "high"), (None, "high")],
)
def test_bands_boundaries(value: float | None, band: str) -> None:
    assert band_of(value) == band


def test_band_not_assessable() -> None:
    assert band_of(0.1, assessable=False) == "not_assessable"


def test_instance_spec_of_reads_the_cloud_sql_tier() -> None:
    from support.estimating import resource

    from stackweight.load.capacity import instance_spec_of

    spec = InstanceSpec(vcpu=2, memory_gib=7.5, network_gbps=None, ebs_mbps=None)
    prices = MemoryPrices()
    prices.specs[("gcp", "db-custom-2-7680", "us-central1")] = spec
    sql = resource(
        "google_sql_database_instance.main",
        attrs={"settings": [{"tier": "db-custom-2-7680"}]},
        region="us-central1",
    )
    assert instance_spec_of(sql, "us-central1", prices) == spec
    assert instance_spec_of(sql, None, prices) is None
    plain = resource("google_sql_database_instance.other", attrs={}, region="us-central1")
    assert instance_spec_of(plain, "us-central1", prices) is None


def test_instance_spec_of_reads_rds_and_elasticache_classes() -> None:
    from support.estimating import resource

    from stackweight.load.capacity import instance_spec_of

    spec = InstanceSpec(vcpu=2, memory_gib=8, network_gbps=None, ebs_mbps=None)
    prices = MemoryPrices()
    prices.specs[("aws", "db.m6i.large", "ap-south-1")] = spec
    prices.specs[("aws", "cache.m6g.large", "ap-south-1")] = spec
    db = resource("aws_db_instance.main", attrs={"instance_class": "db.m6i.large"})
    cache = resource("aws_elasticache_cluster.c", attrs={"node_type": "cache.m6g.large"})
    assert instance_spec_of(db, "ap-south-1", prices) == spec
    assert instance_spec_of(cache, "ap-south-1", prices) == spec


@pytest.mark.parametrize(
    ("address", "attrs", "dimension", "spec", "expected"),
    [
        ("aws_instance.api", {"instance_type": "m6i.large"}, "cpu_ms_per_s", (2, 8), 2000.0),
        (
            "aws_db_instance.main",
            {"instance_class": "db.m6i.large", "engine": "postgres"},
            "connections",
            (2, 8),
            8 * 2**30 / 9531392,
        ),
        (
            "aws_db_instance.big",
            {"instance_class": "db.r6i.16xlarge", "engine": "postgres"},
            "connections",
            (64, 512),
            5000.0,
        ),
        (
            "aws_db_instance.my",
            {"instance_class": "db.m6i.large", "engine": "mysql"},
            "connections",
            (2, 8),
            8 * 2**30 / 12582880,
        ),
    ],
)
def test_builtin_compute_and_database_capacities(
    address: str, attrs: dict, dimension: str, spec: tuple[int, int], expected: float
) -> None:
    from support.estimating import resource

    from stackweight.load.capacity import capacity_for

    found = capacity_for(
        resource(address, attrs=attrs, region="ap-south-1"),
        dimension,
        InstanceSpec(vcpu=spec[0], memory_gib=spec[1], network_gbps=None, ebs_mbps=None),
        LibraryBenchmarks.load_builtin(),
    )
    assert isinstance(found, CapacityFigure)
    assert found.value == pytest.approx(expected)
