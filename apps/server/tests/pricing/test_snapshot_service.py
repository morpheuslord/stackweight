import time
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest

from stackweight.catalog import Catalog
from stackweight.pricing.errors import FetchError
from stackweight.pricing.fetchers.base import PricePart, PriceRow
from stackweight.pricing.fetchers.pages import PageFetcher
from stackweight.pricing.pages import PricePage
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


class Listed:
    """A price list in one piece a service and region; ``down`` names the services that fail."""

    provider = "aws"

    def __init__(self, sizes: dict[str, int], *, down: set[str] | None = None) -> None:
        self.sizes = sizes
        self.down = down or set()
        self.edition: str | None = None
        self.price = "0.01"
        self.read: list[str] = []

    def fetch(self, services: set[str], regions: set[str] | None) -> Iterator[PriceRow]:
        raise AssertionError("read piece by piece")

    def parts(self, service: str, regions: set[str] | None) -> list[PricePart]:
        def read(_: str | None) -> Iterator[PriceRow]:
            self.read.append(service)
            yield from rows(self.sizes.get(service, 0), service=service, price=self.price)
            if service in self.down:
                raise FetchError(f"{service} answered HTTP 503")

        return [PricePart(service, "us-east-1", read, self.edition)]


ASKED = {"AmazonEC2", "AmazonRDS"}


def _careful(settings: Settings) -> SnapshotService:
    return SnapshotService(settings.database_url_sync, batch_size=4, sleep=lambda _: None)


def _active(settings: Settings) -> tuple[dict[str, tuple[int, Decimal]], dict[str, Any]]:
    with psycopg.connect(settings.database_url_sync) as conn:
        found = conn.execute(
            "SELECT p.service, count(*), min(p.usd_per_unit) FROM prices p "
            "JOIN price_snapshots s ON s.id = p.snapshot_id WHERE s.status = 'active' "
            "GROUP BY p.service"
        ).fetchall()
        meta = conn.execute("SELECT meta FROM price_snapshots WHERE status = 'active'").fetchone()
    assert meta is not None
    return {str(s): (int(n), usd) for s, n, usd in found}, meta[0]


def test_a_service_that_fails_keeps_its_last_prices_and_their_age(settings: Settings) -> None:
    service = _careful(settings)
    service.refresh("aws", Listed({"AmazonEC2": 6, "AmazonRDS": 5}), services=ASKED)
    first = _active(settings)[1]["service_states"]["AmazonRDS"]["read_at"]
    for _ in range(2):  # the age is that of the prices, not of the last pull that kept them
        later = Listed({"AmazonEC2": 6, "AmazonRDS": 5}, down={"AmazonRDS"})
        later.price = "0.02"
        result = service.refresh("aws", later, services=ASKED)
        assert result.services == {"AmazonEC2": 6, "AmazonRDS": 5}
        prices, meta = _active(settings)
        assert prices == {"AmazonEC2": (6, Decimal("0.02")), "AmazonRDS": (5, Decimal("0.01"))}
        assert meta["service_states"]["AmazonRDS"]["state"] == "kept"
        assert meta["service_states"]["AmazonRDS"]["read_at"] == first
        assert meta["service_states"]["AmazonEC2"]["read_at"] > first
        assert meta["kept"] == 5
        assert "HTTP 503" in meta["problems"][0]


def test_a_service_that_never_answered_is_named_and_the_others_are_used(settings: Settings) -> None:
    pull = Listed({"AmazonEC2": 6}, down={"AmazonRDS"})
    _careful(settings).refresh("aws", pull, services={*ASKED, "AmazonGone"})
    prices, meta = _active(settings)
    assert set(prices) == {"AmazonEC2"}
    assert {k: v["state"] for k, v in meta["service_states"].items()} == {
        "AmazonEC2": "read",
        "AmazonRDS": "missing",
        "AmazonGone": "missing",
    }
    assert len(meta["problems"]) == 2


def test_a_service_that_lost_rows_is_held_back_alone(settings: Settings) -> None:
    service = _careful(settings)
    service.refresh("aws", Listed({"AmazonEC2": 6, "AmazonRDS": 10}), services=ASKED)
    later = Listed({"AmazonEC2": 6, "AmazonRDS": 3})
    later.price = "0.02"
    service.refresh("aws", later, services=ASKED)
    prices, meta = _active(settings)
    assert prices == {"AmazonEC2": (6, Decimal("0.02")), "AmazonRDS": (10, Decimal("0.01"))}
    assert meta["service_states"]["AmazonRDS"]["state"] == "kept"
    assert meta["service_rows"] == {"AmazonEC2": 6, "AmazonRDS": 10}
    service.refresh("aws", later, services=ASKED, force=True)
    assert _active(settings)[0]["AmazonRDS"] == (3, Decimal("0.02"))


def test_the_same_edition_is_carried_over_without_a_download(settings: Settings) -> None:
    service = _careful(settings)
    pull = Listed({"AmazonEC2": 6, "AmazonRDS": 5})
    pull.edition = "20261228"
    service.refresh("aws", pull, services=ASKED)
    pull.read.clear()
    result = service.refresh("aws", pull, services=ASKED)
    assert pull.read == []
    assert result.services == {"AmazonEC2": 6, "AmazonRDS": 5}
    assert _active(settings)[1]["service_states"]["AmazonEC2"]["state"] == "unchanged"
    pull.edition = "20261229"
    service.refresh("aws", pull, services=ASKED)
    assert set(pull.read) == ASKED


def test_a_list_that_gives_nothing_leaves_the_active_prices(settings: Settings) -> None:
    service = _careful(settings)
    sizes = {"AmazonEC2": 6, "AmazonRDS": 5}
    service.refresh("aws", Listed(sizes), services=ASKED)
    with pytest.raises(SnapshotRejected, match="HTTP 503"):
        service.refresh("aws", Listed(sizes, down=ASKED), services=ASKED)
    assert _snapshots(settings) == [("active", 11), ("failed", 0)]


def test_asking_for_fewer_regions_is_no_loss(settings: Settings) -> None:
    class Regions(Listed):
        def parts(self, service: str, regions: set[str] | None) -> list[PricePart]:
            def part(region: str) -> PricePart:
                def read(_: str | None) -> Iterator[PriceRow]:
                    for row in rows(6, service=service):
                        yield row.model_copy(update={"region": region})

                return PricePart(service, region, read)

            return [part(r) for r in ("us-east-1", "eu-west-1", "ap-south-1") if r in regions]  # type: ignore[operator]

    service = _careful(settings)
    everywhere = {"us-east-1", "eu-west-1", "ap-south-1"}
    service.refresh("aws", Regions({}), services={"AmazonEC2"}, regions=everywhere)
    result = service.refresh("aws", Regions({}), services={"AmazonEC2"}, regions={"us-east-1"})
    assert result.services == {"AmazonEC2": 6}


def _page(amount: str, builds: str = "2") -> PageFetcher:
    recipes = [
        {"sku": "traffic", "unit": "GB", "phrase": "Traffic {amount} per GB"},
        {"sku": "builds", "unit": "h", "phrase": "Builds {amount} per hour"},
    ]
    page = PricePage.model_validate(
        {
            "reference": "https://example.com/pricing",
            "url": "https://example.com/pricing.md",
            "service": "Platform",
            "prices": recipes,
        }
    )
    text = f"Traffic ${amount} per GB\n\nBuilds ${builds} per hour\n"
    client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, text=text)))
    return PageFetcher("vercel", [page], client)


def test_a_page_price_that_jumps_is_held_back_until_a_pull_is_forced(settings: Settings) -> None:
    service = _service(settings)

    def prices(fetcher: PageFetcher, *, force: bool = False) -> tuple[list[Decimal], Any]:
        service.refresh("vercel", fetcher, services={"Platform"}, force=force)
        with psycopg.connect(settings.database_url_sync) as conn:
            found = conn.execute(
                "SELECT p.usd_per_unit FROM prices p JOIN price_snapshots s "
                "ON s.id = p.snapshot_id WHERE s.status = 'active' ORDER BY p.attributes->>'price'"
            ).fetchall()
            meta = conn.execute("SELECT meta FROM price_snapshots WHERE status = 'active'")
            return [usd for (usd,) in found], (meta.fetchone() or ({},))[0]

    assert prices(_page("0.15"))[0] == [2, Decimal("0.15")]
    # Another price beside it still follows its page.
    held, meta = prices(_page("20", builds="3"))
    assert held == [3, Decimal("0.15")]
    assert meta["kept"] == 1
    assert "traffic: the page now gives $20, far from the last $0.15" in meta["problems"][0]
    assert prices(_page("0.40"))[0] == [2, Decimal("0.40")]
    assert prices(_page("20"), force=True)[0] == [2, 20]
