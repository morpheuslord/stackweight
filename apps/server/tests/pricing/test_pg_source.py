from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.matcher import filters_match
from stackweight.pricing.source import PriceQuery
from stackweight_server.pricing.pg_source import NO_SNAPSHOT, PgPriceSource, aws_instance_spec
from stackweight_server.pricing.snapshot_service import SnapshotService
from stackweight_server.settings import Settings

ATTRIBUTES = [
    {"usagetype": "USE1-NatGateway-Hours", "operation": "NatGateway"},
    {"usagetype": "EU-NatGateway-Hours", "operation": "NatGateway"},
    {"usagetype": "BoxUsage:t3.micro", "operation": "RunInstances", "capacitystatus": "Used"},
    {"usagetype": "SpotUsage:t3.micro", "operation": "RunInstances:SV001"},
    {"usagetype": "100%_off", "operation": "Odd_Name"},
    {
        "instanceType": "m5.large",
        "vcpu": "2",
        "memory": "8 GiB",
        "networkPerformance": "Up to 10 Gigabit",
        "dedicatedEbsThroughput": "Up to 4750 Mbps",
        "usagetype": "BoxUsage:m5.large",
    },
]

FILTERS = [
    {"usagetype": "*-NatGateway-Hours"},
    {"usagetype": "BoxUsage*"},
    {"usagetype": "*t3.micro*"},
    {"usagetype": "*"},
    {"usagetype_suffix": "Hours"},
    {"usagetype_name": "NatGateway-Hours"},
    {"usagetype_name": "BoxUsage:m5.large"},
    {"usagetype_name": "Gateway-Hours"},
    {"missing_name": "x"},
    {"usagetype_prefix": "Spot"},
    {"usagetype_contains": "t3"},
    {"operation_not_contains": "SV0"},
    {"operation_not_contains": "_"},
    {"operation_not_contains": "SV0|_"},
    {"usagetype_prefix": "100%"},
    {"usagetype_contains": "%"},
    {"operation": "RunInstances", "capacitystatus": "Used"},
    {"missing": "x"},
    {"missing_contains": "x"},
    {"missing_not_contains": "x"},
    {"usagetype": "100%_off"},
    {"usagetype_isuffix": "-NATGATEWAY-hours"},
    {"usagetype_isuffix": "boxusage:M5.Large"},
    {"usagetype_isuffix": "%"},
    {"missing_isuffix": "x"},
]


def _rows(region: str = "us-east-1", price: str = "1") -> Iterator[PriceRow]:
    for i, attributes in enumerate(ATTRIBUTES):
        yield PriceRow(
            provider="aws",
            service="AmazonEC2",
            sku=f"SKU{i}",
            region=region,
            unit="Hrs",
            usd_per_unit=Decimal(price),
            term="on_demand",
            attributes=attributes,
            effective_from=date(2026, 12, 1),
        )


class Fetcher:
    provider = "aws"

    def __init__(self, region: str = "us-east-1", price: str = "1") -> None:
        self.region, self.price = region, price

    def fetch(self, services: set[str], regions: set[str] | None) -> Iterator[PriceRow]:
        return _rows(self.region, self.price)


def _query(filters: dict[str, str], region: str = "us-east-1") -> PriceQuery:
    return PriceQuery(
        provider="aws",
        service="AmazonEC2",
        region=region,
        unit=None,
        filters=filters,
        term="on_demand",
    )


@pytest.fixture
def source(settings: Settings) -> Iterator[PgPriceSource]:
    SnapshotService(settings.database_url_sync).refresh(
        "aws", Fetcher(), services={"AmazonEC2"}, force=True
    )
    found = PgPriceSource(settings.database_url_sync, snapshot_ttl_seconds=0)
    yield found
    found.close()


@pytest.mark.parametrize(
    "filters", FILTERS, ids=lambda f: ",".join(f"{k}={v}" for k, v in f.items())
)
def test_sql_filters_match_like_filters_match(
    source: PgPriceSource, filters: dict[str, str]
) -> None:
    expected = sorted(
        f"SKU{i}" for i, attributes in enumerate(ATTRIBUTES) if filters_match(attributes, filters)
    )
    sql_only = [sku for (sku,) in source._execute(*_where(filters))]
    assert sorted(p.sku for p in source.find(_query(filters))) == expected
    if any(key.endswith("_name") for key in filters):
        assert set(sql_only) >= set(expected)  # the region code is checked on the rows read
    else:
        assert sorted(sql_only) == expected


def _where(filters: dict[str, str]) -> tuple[object, list[object]]:
    from psycopg import sql

    from stackweight_server.pricing.pg_source import filter_condition

    parts, params = [], []
    for key, wanted in sorted(filters.items()):
        condition, extra = filter_condition(key, wanted)
        parts.append(condition)
        params.extend(extra)
    statement = sql.SQL("SELECT sku FROM prices WHERE {}").format(sql.SQL(" AND ").join(parts))
    return statement, params


def test_find_uses_active_snapshot_only(settings: Settings, source: PgPriceSource) -> None:
    loader = SnapshotService(settings.database_url_sync)
    first = source.snapshot_id("aws")
    loader.refresh("aws", Fetcher(price="2"), services={"AmazonEC2"}, force=True)
    second = source.snapshot_id("aws")
    assert first != second
    points = source.find(_query({"usagetype": "BoxUsage:t3.micro"}))
    assert [(p.usd_per_unit, p.snapshot_id) for p in points] == [(Decimal(2), second)]


def test_no_cross_region_rows(source: PgPriceSource) -> None:
    assert source.find(_query({"usagetype": "*"}, region="eu-west-1")) == []


def test_provider_without_snapshot(source: PgPriceSource) -> None:
    assert source.snapshot_id("gcp") == NO_SNAPSHOT
    query = _query({}).model_copy(update={"provider": "gcp"})
    assert source.find(query) == []
    assert source.instance_spec("oracle", "VM.Standard3.Flex", "us-ashburn-1") is None


def test_results_are_cached(source: PgPriceSource) -> None:
    query = _query({"usagetype": "BoxUsage*"})
    first = source.find(query)
    source._execute = None  # type: ignore[assignment,method-assign]
    source._ttl = 3600
    source._snapshots = {"aws": (float("inf"), first[0].snapshot_id)}
    assert source.find(query) == first
    source.clear_cache()


def test_aws_instance_spec(source: PgPriceSource) -> None:
    spec = source.instance_spec("aws", "m5.large", "us-east-1")
    assert spec is not None
    assert (spec.vcpu, spec.memory_gib, spec.network_gbps, spec.ebs_mbps) == (2, 8.0, None, None)
    assert source.instance_spec("aws", "m5.large", "eu-west-1") is None
    assert aws_instance_spec({"vcpu": "4"}) is None
    sustained = aws_instance_spec(
        {"vcpu": "4", "memory": "16 GiB", "networkPerformance": "12.5 Gigabit"}
    )
    assert sustained is not None and sustained.network_gbps == 12.5


@pytest.mark.parametrize(
    ("provider", "name", "expected"),
    [
        ("gcp", "n2-standard-2", (2, 8.0)),
        ("gcp", "e2-highcpu-4", (4, 4.0)),
        ("azure", "Standard_D2s_v5", (2, 8.0)),
        ("azure", "standard_d4s_v5", (4, 16.0)),
    ],
)
def test_published_instance_spec_without_snapshot(
    source: PgPriceSource, provider: str, name: str, expected: tuple[int, float]
) -> None:
    # Azure and GCP price lists carry no machine sizes; the published size files answer,
    # whether or not the provider has an active price snapshot, and in any region.
    assert source.snapshot_id(provider) == NO_SNAPSHOT
    spec = source.instance_spec(provider, name, "anywhere")
    assert spec is not None
    assert (spec.vcpu, spec.memory_gib, spec.network_gbps, spec.ebs_mbps) == (
        *expected,
        None,
        None,
    )


def test_published_instance_spec_unknown_name(source: PgPriceSource) -> None:
    assert source.instance_spec("gcp", "n2-standard-3", "us-central1") is None
    assert source.instance_spec("azure", "Standard_Nope_v9", "westeurope") is None


def test_exact_filter_names_the_key_as_a_literal() -> None:
    # The planner matches an expression index only when the key is a constant in the SQL.
    from stackweight_server.pricing.pg_source import filter_condition

    condition, params = filter_condition("instanceType", "m5.large")
    assert condition.as_string(None) == "(attributes ->> 'instanceType') = %s"
    assert params == ["m5.large"]
    quoted, _ = filter_condition("it's", "x")
    assert quoted.as_string(None) == "(attributes ->> 'it''s') = %s"


def test_instance_specs_are_cached(source: PgPriceSource) -> None:
    calls: list[object] = []
    execute = source._execute

    def counted(query: object, params: list[object]) -> list[tuple[object, ...]]:
        calls.append(params)
        return execute(query, params)  # type: ignore[arg-type]

    source._ttl = 3600
    source._execute = counted  # type: ignore[assignment,method-assign]
    for _ in range(3):
        assert source.instance_spec("aws", "m5.large", "us-east-1") is not None
        assert source.instance_spec("aws", "db.m5.large", "us-east-1") is None
    # a database size is described by the database price list, not by EC2
    assert len([p for p in calls if "AmazonEC2" in p]) == 1
    assert len([p for p in calls if "AmazonRDS" in p]) == 1
    source.clear_cache()
    assert source.instance_spec("aws", "m5.large", "us-east-1") is not None
    assert len([p for p in calls if "AmazonEC2" in p]) == 2


def _many_rows(regions: int, types: int) -> Iterator[PriceRow]:
    for r in range(regions):
        for t in range(types):
            for family in ("Compute Instance", "Storage"):
                yield PriceRow(
                    provider="aws",
                    service="AmazonEC2",
                    sku=f"SKU-{r}-{t}-{family[0]}",
                    region=f"region-{r}",
                    unit="Hrs",
                    usd_per_unit=Decimal("0.1"),
                    term="on_demand",
                    attributes={
                        "instanceType": f"type{t}.large",
                        "productFamily": family,
                        "operatingSystem": "Linux",
                        "tenancy": "Shared",
                    },
                    effective_from=date(2026, 12, 1),
                )


class ManyFetcher:
    provider = "aws"

    def fetch(self, services: set[str], regions: set[str] | None) -> Iterator[PriceRow]:
        return _many_rows(regions=8, types=1500)


@pytest.mark.parametrize(
    ("filters", "index"),
    [
        (
            {
                "instanceType": "type7.large",
                "productFamily": "Compute Instance",
                "operatingSystem": "Linux",
                "tenancy": "Shared",
            },
            "ix_prices_instance_type",
        ),
        ({"productFamily": "Storage", "instanceType": "type*"}, "ix_prices_product_family"),
    ],
)
def test_price_queries_use_the_attribute_indexes(
    settings: Settings, filters: dict[str, str], index: str
) -> None:
    # With every AWS region loaded a service and region holds about 270,000 rows (EC2); a
    # query that reads them all takes a quarter of a second, so it must use an index on
    # the attribute it filters on. The import analyses the table, so the plan is realistic.
    import psycopg

    from stackweight_server.pricing.pg_source import find_statement

    SnapshotService(settings.database_url_sync).refresh(
        "aws", ManyFetcher(), services={"AmazonEC2"}, force=True
    )
    source = PgPriceSource(settings.database_url_sync)
    try:
        snapshot = source.snapshot_id("aws")
        query = _query(filters, region="region-3")
        statement, params = find_statement(snapshot, query)
        with psycopg.connect(settings.database_url_sync) as conn:
            explained = conn.execute(
                psycopg.sql.SQL("EXPLAIN (FORMAT JSON) {}").format(statement), params
            ).fetchone()
        assert explained is not None
        assert index in str(explained[0])
        assert len(source.find(query)) == (1 if "type7.large" in filters.values() else 1500)
    finally:
        source.close()


def test_find_streams_rows_instead_of_fetching_them_all(source: PgPriceSource) -> None:
    snapshot = source.snapshot_id("aws")
    source._execute = None  # type: ignore[assignment,method-assign]
    source._ttl = 3600
    source._snapshots = {"aws": (float("inf"), snapshot)}
    found = source.find(_query({"usagetype": "*"}))
    assert sorted(p.sku for p in found) == [f"SKU{i}" for i in range(len(ATTRIBUTES))]


def test_cache_is_bounded_by_price_points(settings: Settings) -> None:
    SnapshotService(settings.database_url_sync).refresh(
        "aws", Fetcher(), services={"AmazonEC2"}, force=True
    )
    small = PgPriceSource(settings.database_url_sync, cache_points=3)
    try:
        everything = _query({"usagetype": "*"})
        assert len(small.find(everything)) == len(ATTRIBUTES)
        assert small._cache == {}  # more points than the cap: returned, not kept
        nat = _query({"usagetype": "*-NatGateway-Hours"})
        box = _query({"usagetype": "BoxUsage*"})
        assert len(small.find(nat)) == 2
        assert len(small.find(box)) == 2
        assert len(small._cache) == 1  # the older two-point result was evicted
        assert small._cached_points == 2
        small.clear_cache()
        assert small._cached_points == 0
    finally:
        small.close()


def test_a_restart_of_postgresql_is_not_noticed(settings: Settings) -> None:
    connections: list[psycopg.Connection[object]] = []

    def connect() -> psycopg.Connection[object]:
        connections.append(psycopg.connect(settings.database_url_sync, autocommit=True))
        return connections[-1]

    source = PgPriceSource("", connect=connect, snapshot_ttl_seconds=0)
    assert source.snapshot_id("aws") == NO_SNAPSHOT
    with psycopg.connect(settings.database_url_sync, autocommit=True) as other:
        other.execute("SELECT pg_terminate_backend(%s)", [connections[0].info.backend_pid])
    assert source.snapshot_id("aws") == NO_SNAPSHOT
    assert len(connections) == 2
    source.close()


def test_a_database_that_stays_away_is_an_error(settings: Settings) -> None:
    kept = psycopg.connect(settings.database_url_sync, autocommit=True)
    first = [kept]

    def connect() -> psycopg.Connection[object]:
        if first:
            return first.pop()
        raise psycopg.OperationalError("connection refused")

    source = PgPriceSource("", connect=connect, snapshot_ttl_seconds=0)
    source.snapshot_id("aws")
    with psycopg.connect(settings.database_url_sync, autocommit=True) as other:
        other.execute("SELECT pg_terminate_backend(%s)", [kept.info.backend_pid])
    with pytest.raises(psycopg.OperationalError, match="refused"):
        source.snapshot_id("aws")
