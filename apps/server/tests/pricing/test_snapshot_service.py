import time
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from stackweight.catalog import Catalog
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import SnapshotCorrupt, write_snapshot
from stackweight_server.pricing.snapshot_service import (
    SnapshotRejected,
    SnapshotService,
    catalog_services,
    row_count_problems,
)
from stackweight_server.settings import Settings


def rows(count: int, *, service: str = "AmazonEC2", price: str = "0.01") -> list[PriceRow]:
    return [
        PriceRow(
            provider="aws",
            service=service,
            sku=f"SKU{i}",
            region="us-east-1",
            unit="Hrs",
            usd_per_unit=Decimal(price),
            term="on_demand",
            attributes={"instanceType": f"t{i}.micro", "usagetype": f"BoxUsage:t{i}.micro"},
            effective_from=date(2026, 12, 1),
        )
        for i in range(count)
    ]


class FakeFetcher:
    provider = "aws"

    def __init__(self, items: list[PriceRow], fail_after: int | None = None) -> None:
        self.items = items
        self.fail_after = fail_after
        self.asked: tuple[set[str], set[str] | None] | None = None

    def fetch(self, services: set[str], regions: set[str] | None) -> Iterator[PriceRow]:
        self.asked = (services, regions)
        for i, row in enumerate(self.items):
            if self.fail_after is not None and i >= self.fail_after:
                raise ConnectionError("network went away")
            yield row


def _snapshots(settings: Settings) -> list[tuple[str, int]]:
    with psycopg.connect(settings.database_url_sync) as conn:
        found = conn.execute(
            "SELECT status, row_count FROM price_snapshots ORDER BY started_at, id"
        ).fetchall()
    return [(str(s), int(c)) for s, c in found]


def _price_rows(settings: Settings) -> int:
    with psycopg.connect(settings.database_url_sync) as conn:
        return int(conn.execute("SELECT count(*) FROM prices").fetchone()[0])  # type: ignore[index]


def _service(settings: Settings, keep: int = 3) -> SnapshotService:
    return SnapshotService(settings.database_url_sync, keep=keep, batch_size=4)


def test_refresh_activates_on_success(settings: Settings) -> None:
    fetcher = FakeFetcher(rows(10))
    result = _service(settings).refresh("aws", fetcher, services={"AmazonEC2"}, regions=None)
    assert result.row_count == 10 and result.services == {"AmazonEC2": 10}
    assert fetcher.asked == ({"AmazonEC2"}, None)
    assert _snapshots(settings) == [("active", 10)]


def test_refresh_rejects_large_row_count_drop(settings: Settings) -> None:
    service = _service(settings)
    service.refresh("aws", FakeFetcher(rows(10)), services={"AmazonEC2"})
    with pytest.raises(SnapshotRejected) as caught:
        service.refresh("aws", FakeFetcher(rows(7)), services={"AmazonEC2"})
    assert "AmazonEC2" in caught.value.reasons[0]
    assert _snapshots(settings) == [("active", 10), ("failed", 0)]
    assert _price_rows(settings) == 10


def test_refresh_force_overrides_validation(settings: Settings) -> None:
    service = _service(settings)
    service.refresh("aws", FakeFetcher(rows(10)), services={"AmazonEC2"})
    service.refresh("aws", FakeFetcher(rows(3)), services={"AmazonEC2"}, force=True)
    assert _snapshots(settings) == [("superseded", 10), ("active", 3)]


def test_small_drop_is_accepted(settings: Settings) -> None:
    service = _service(settings)
    service.refresh("aws", FakeFetcher(rows(10)), services={"AmazonEC2"})
    service.refresh("aws", FakeFetcher(rows(8)), services={"AmazonEC2"})
    assert _snapshots(settings)[-1] == ("active", 8)


def test_failed_refresh_keeps_previous_active(settings: Settings) -> None:
    service = _service(settings)
    service.refresh("aws", FakeFetcher(rows(10)), services={"AmazonEC2"})
    with pytest.raises(ConnectionError):
        service.refresh("aws", FakeFetcher(rows(10), fail_after=6), services={"AmazonEC2"})
    assert _snapshots(settings) == [("active", 10), ("failed", 0)]
    assert _price_rows(settings) == 10


def test_old_snapshots_pruned(settings: Settings) -> None:
    service = _service(settings, keep=2)
    for _ in range(4):
        service.refresh("aws", FakeFetcher(rows(5)), services={"AmazonEC2"})
    assert _snapshots(settings) == [("superseded", 5), ("active", 5)]
    assert _price_rows(settings) == 10


def test_import_file_round_trip(settings: Settings, tmp_path: Path) -> None:
    path = tmp_path / "aws.jsonl.gz"
    write_snapshot(rows(6), path, provider="aws", source="test")
    result = _service(settings).import_file(path)
    assert result.row_count == 6
    with psycopg.connect(settings.database_url_sync) as conn:
        source, meta = conn.execute("SELECT source, meta FROM price_snapshots").fetchone()  # type: ignore[misc]
        attributes = conn.execute("SELECT attributes FROM prices WHERE sku = 'SKU1'").fetchone()
    assert source == "import" and meta["file_source"] == "test"
    assert attributes == ({"instanceType": "t1.micro", "usagetype": "BoxUsage:t1.micro"},)


def _analyze_count(settings: Settings) -> int:
    with psycopg.connect(settings.database_url_sync) as conn:
        row = conn.execute(
            "SELECT analyze_count FROM pg_stat_user_tables WHERE relname = 'prices'"
        ).fetchone()
    return int(row[0]) if row else 0


def test_load_analyses_the_price_table(settings: Settings) -> None:
    # Without fresh statistics the planner reads every row of a service and region for
    # each price query until autovacuum gets to the table.
    before = _analyze_count(settings)
    _service(settings).refresh("aws", FakeFetcher(rows(6)), services={"AmazonEC2"})
    deadline = time.monotonic() + 10
    while _analyze_count(settings) <= before and time.monotonic() < deadline:
        time.sleep(0.2)
    assert _analyze_count(settings) > before


def test_import_corrupt_file_fails_cleanly(settings: Settings, tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl.gz"
    path.write_bytes(b"not gzip")
    with pytest.raises(SnapshotCorrupt):
        _service(settings).import_file(path)
    assert _snapshots(settings) == []


def test_rows_for_another_provider_rejected(settings: Settings) -> None:
    other = [r.model_copy(update={"provider": "azure"}) for r in rows(2)]
    with pytest.raises(ValueError, match="azure"):
        _service(settings).refresh("aws", FakeFetcher(other), services={"AmazonEC2"})
    assert _snapshots(settings) == [("failed", 0)]


def test_row_count_problems_names_vanished_service() -> None:
    assert row_count_problems({"A": 10, "B": 5}, {"A": 10}) == [
        "B has 0 rows, down from 5; more than 20 percent fewer"
    ]
    assert row_count_problems({}, {"A": 1}) == []


def test_catalog_services_lists_price_services() -> None:
    services = catalog_services(Catalog.load_builtin(), "aws")
    assert "AmazonEC2" in services
    assert all(isinstance(s, str) and s for s in services)


def test_activation_records_rows_per_service_and_region(settings: Settings) -> None:
    items = [*rows(3), *rows(2, service="AmazonS3")]
    _service(settings).refresh("aws", FakeFetcher(items), services={"AmazonEC2", "AmazonS3"})
    with psycopg.connect(settings.database_url_sync) as conn:
        meta = conn.execute("SELECT meta FROM price_snapshots").fetchone()[0]  # type: ignore[index]
    assert meta["region_rows"] == {"AmazonEC2": {"us-east-1": 3}, "AmazonS3": {"us-east-1": 2}}
