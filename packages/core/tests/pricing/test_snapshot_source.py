"""The price source over snapshot files. Prices here are made up for tests."""

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from stackweight.pricing.errors import PricingError, SnapshotCorrupt
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import write_snapshot
from stackweight.pricing.snapshot_source import SnapshotPriceSource, snapshot_id
from stackweight.pricing.source import InstanceSpec, PriceQuery

CREATED = datetime(2026, 12, 1, 6, 30, tzinfo=UTC)


def row(sku: str, price: str, **kw: object) -> PriceRow:
    data: dict[str, object] = {
        "provider": "aws",
        "service": "AmazonEC2",
        "sku": sku,
        "region": "us-east-1",
        "unit": "Hrs",
        "usd_per_unit": price,
        "term": "on_demand",
        "attributes": {},
        "effective_from": date(2026, 12, 1),
    }
    data.update(kw)
    return PriceRow.model_validate(data)


X9 = {
    "instanceType": "x9.fictional",
    "usagetype": "BoxUsage:x9.fictional",
    "vcpu": "4",
    "memory": "16 GiB",
    "networkPerformance": "Up to 12500 Megabit",
    "dedicatedEbsThroughput": "Up to 2085 Mbps",
}


def aws_rows() -> list[PriceRow]:
    return [
        row("X9", "0.1000", attributes=X9),
        row("X9-EU", "0.1100", region="eu-west-1", attributes=X9),
        row("X9-RI", "0.0600", term="reserved", attributes=X9),
        row("T9", "0.0100", attributes={"instanceType": "t9.fictional", "vcpu": "2"}),
        row(
            "EGRESS",
            "0.09",
            service="AWSDataTransfer",
            unit="GB",
            tier_end="10240",
            attributes={"usagetype": "DataTransfer-Out-Bytes"},
        ),
        row(
            "EGRESS",
            "0.085",
            service="AWSDataTransfer",
            unit="GB",
            tier_start="10240",
            attributes={"usagetype": "DataTransfer-Out-Bytes"},
        ),
    ]


def snapshot(tmp_path: Path, rows: list[PriceRow], provider: str = "aws") -> Path:
    path = tmp_path / f"{provider}.jsonl.gz"
    write_snapshot(rows, path, provider=provider, source="test", created_at=CREATED)
    return path


def query(**kw: object) -> PriceQuery:
    data: dict[str, object] = {
        "provider": "aws",
        "service": "AmazonEC2",
        "region": "us-east-1",
        "unit": "Hrs",
        "filters": {},
        "term": "on_demand",
    }
    data.update(kw)
    return PriceQuery.model_validate(data)


@pytest.fixture
def source(tmp_path: Path) -> SnapshotPriceSource:
    return SnapshotPriceSource.load([snapshot(tmp_path, aws_rows())])


def test_find_matches_service_region_term_unit_and_filters(source: SnapshotPriceSource) -> None:
    (point,) = source.find(query(filters={"instanceType": "x9.fictional"}))
    assert point.sku == "X9"
    assert point.usd_per_unit == Decimal("0.1000")
    assert point.attributes == X9
    assert point.snapshot_id == source.snapshot_id("aws")


def test_find_never_falls_back_to_another_region(source: SnapshotPriceSource) -> None:
    assert source.find(query(region="ap-south-2")) == []
    (point,) = source.find(query(region="eu-west-1"))
    assert point.sku == "X9-EU"


def test_find_filters_term_and_unit(source: SnapshotPriceSource) -> None:
    (point,) = source.find(query(term="reserved"))
    assert point.sku == "X9-RI"
    assert source.find(query(unit="GB")) == []
    assert {p.sku for p in source.find(query(unit=None))} == {"X9", "T9"}


def test_find_returns_tiers(source: SnapshotPriceSource) -> None:
    tiers = source.find(query(service="AWSDataTransfer", unit="GB"))
    assert [(p.tier_start, p.tier_end) for p in tiers] == [
        (Decimal(0), Decimal(10240)),
        (Decimal(10240), None),
    ]


def test_unknown_provider_finds_nothing(source: SnapshotPriceSource) -> None:
    assert source.find(query(provider="gcp")) == []
    assert source.providers == ("aws",)


def test_snapshot_id_names_provider_time_and_hash(tmp_path: Path) -> None:
    path = snapshot(tmp_path, aws_rows())
    source = SnapshotPriceSource.load([path])
    header = source.headers["aws"]
    assert source.snapshot_id("aws") == snapshot_id(header)
    assert source.snapshot_id("aws") == f"aws-20261201T063000Z-{header.sha256_of_rows[:12]}"


def test_snapshot_id_for_missing_provider_raises(source: SnapshotPriceSource) -> None:
    with pytest.raises(PricingError, match="no price snapshot for azure"):
        source.snapshot_id("azure")


def test_two_snapshots_for_one_provider_rejected(tmp_path: Path) -> None:
    first = snapshot(tmp_path, aws_rows())
    second = tmp_path / "again.jsonl.gz"
    write_snapshot(aws_rows()[:1], second, provider="aws", source="test", created_at=CREATED)
    with pytest.raises(PricingError, match="two price snapshots for aws"):
        SnapshotPriceSource.load([first, second])


def test_several_providers_load_together(tmp_path: Path) -> None:
    azure = row(
        "VM",
        "0.2",
        provider="azure",
        service="Virtual Machines",
        region="westeurope",
        unit="1 Hour",
        attributes={"armSkuName": "Standard_X9"},
    )
    source = SnapshotPriceSource.load(
        [snapshot(tmp_path, aws_rows()), snapshot(tmp_path, [azure], "azure")]
    )
    assert source.providers == ("aws", "azure")
    found = source.find(
        query(provider="azure", service="Virtual Machines", region="westeurope", unit=None)
    )
    assert [p.sku for p in found] == ["VM"]


def test_corrupt_snapshot_raises(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jsonl.gz"
    bad.write_bytes(b"not gzip")
    with pytest.raises(SnapshotCorrupt):
        SnapshotPriceSource.load([bad])


def test_aws_instance_spec_from_price_attributes(source: SnapshotPriceSource) -> None:
    spec = source.instance_spec("aws", "x9.fictional", "us-east-1")
    assert spec == InstanceSpec(vcpu=4, memory_gib=16.0, network_gbps=12.5, ebs_mbps=2085.0)


def test_aws_instance_spec_missing_pieces(source: SnapshotPriceSource) -> None:
    assert source.instance_spec("aws", "t9.fictional", "us-east-1") is None  # no memory
    assert source.instance_spec("aws", "x9.fictional", "ap-south-2") is None
    assert source.instance_spec("aws", "nope", "us-east-1") is None
    assert source.instance_spec("azure", "Standard_X9", "westeurope") is None
    assert source.instance_spec("oracle", "VM.Standard3.Flex", "eu-frankfurt-1") is None


def test_azure_and_gcp_sizes_come_from_published_data(source: SnapshotPriceSource) -> None:
    # The sizes do not depend on the region or on a loaded snapshot for the provider.
    assert source.instance_spec("azure", "Standard_D2s_v3", "westeurope") == InstanceSpec(
        vcpu=2, memory_gib=8.0, network_gbps=None, ebs_mbps=None
    )
    assert source.instance_spec("azure", "standard_b2s", "eastus") == InstanceSpec(
        vcpu=2, memory_gib=4.0, network_gbps=None, ebs_mbps=None
    )
    assert source.instance_spec("gcp", "e2-standard-4", "us-central1") == InstanceSpec(
        vcpu=4, memory_gib=16.0, network_gbps=None, ebs_mbps=None
    )
    assert source.instance_spec("gcp", "e2-small", "us-central1") is None


@pytest.mark.parametrize(
    ("text", "gbps"),
    [
        ("10 Gigabit", 10.0),
        ("Up to 5 Gigabit", 5.0),
        ("Up to 12500 Megabit", 12.5),
        ("25000 Megabit", 25.0),
        ("Low to Moderate", None),
        ("", None),
    ],
)
def test_network_performance_parsing(tmp_path: Path, text: str, gbps: float | None) -> None:
    attrs = {"instanceType": "n9.fictional", "vcpu": "2", "memory": "8 GiB"}
    if text:
        attrs["networkPerformance"] = text
    source = SnapshotPriceSource.load([snapshot(tmp_path, [row("N9", "0.1", attributes=attrs)])])
    spec = source.instance_spec("aws", "n9.fictional", "us-east-1")
    assert spec is not None
    assert spec.network_gbps == gbps
    assert spec.ebs_mbps is None


def test_malformed_size_attributes_give_no_spec(tmp_path: Path) -> None:
    attrs = {"instanceType": "z9.fictional", "vcpu": "many", "memory": "lots"}
    source = SnapshotPriceSource.load([snapshot(tmp_path, [row("Z9", "0.1", attributes=attrs)])])
    assert source.instance_spec("aws", "z9.fictional", "us-east-1") is None


def test_rows_need_a_header_for_their_provider() -> None:
    with pytest.raises(PricingError, match="without a snapshot header"):
        SnapshotPriceSource({}, [row("X9", "0.1")])
