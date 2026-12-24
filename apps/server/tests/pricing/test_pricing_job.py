from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import psycopg
import pytest
from dramatiq.brokers.stub import StubBroker
from pydantic import SecretStr
from support.platform_prices import page_fetcher

from stackweight.pricing.errors import FetchError
from stackweight.pricing.fetchers import (
    AwsBulkFetcher,
    AzureRetailFetcher,
    GcpCatalogFetcher,
    PageFetcher,
)
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import write_snapshot
from stackweight_server.jobs.pricing_job import (
    PricingNotConfigured,
    build_fetcher,
    import_upload,
    refresh_provider,
    register_pricing_actors,
)
from stackweight_server.jobs.runtime import builtin_catalog
from stackweight_server.pricing.regions import regions_limit
from stackweight_server.pricing.snapshot_service import SnapshotResult
from stackweight_server.settings import Settings


def _row() -> PriceRow:
    return PriceRow(
        provider="azure",
        service="Virtual Machines",
        sku="S1",
        region="eastus",
        unit="1 Hour",
        usd_per_unit=Decimal("0.1"),
        term="on_demand",
        attributes={"skuName": "B1s"},
        effective_from=date(2026, 12, 1),
    )


class Fetcher:
    provider = "azure"

    def __init__(self) -> None:
        self.asked: tuple[set[str], set[str] | None] | None = None

    def fetch(self, services: set[str], regions: set[str] | None) -> Iterator[PriceRow]:
        self.asked = (services, regions)
        yield _row()


def test_build_fetcher(settings: Settings) -> None:
    with httpx.Client() as client:
        assert isinstance(build_fetcher("aws", settings, client), AwsBulkFetcher)
        assert isinstance(build_fetcher("azure", settings, client), AzureRetailFetcher)
        with pytest.raises(PricingNotConfigured):
            build_fetcher("gcp", settings, client)
        keyed = settings.model_copy(update={"gcp_pricing_api_key": SecretStr("key")})
        assert isinstance(build_fetcher("gcp", keyed, client), GcpCatalogFetcher)
        assert isinstance(build_fetcher("vercel", settings, client), PageFetcher)
        with pytest.raises(PricingNotConfigured):
            build_fetcher("snowflake", settings, client)
        with pytest.raises(PricingNotConfigured):
            build_fetcher("oracle", settings, client)


def test_refresh_provider_uses_catalog_services_and_regions(settings: Settings) -> None:
    fetcher = Fetcher()
    regional = settings.model_copy(update={"pricing_regions": ["eastus"]})
    result = refresh_provider(regional, "azure", factory=lambda *_: fetcher)
    assert result.row_count == 1
    assert fetcher.asked is not None
    services, regions = fetcher.asked
    assert regions == {"eastus"} and services


def test_chosen_regions_limit_price_lists_but_not_published_pages(settings: Settings) -> None:
    chosen = settings.model_copy(update={"pricing_regions": ["ap-south-1"]})
    assert regions_limit(chosen, "aws") == ["ap-south-1"]
    assert regions_limit(chosen, "vercel") is None
    assert regions_limit(settings, "aws") is None


def test_import_upload_deletes_file(settings: Settings) -> None:
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    path = settings.upload_dir / "p.jsonl.gz"
    write_snapshot([_row()], path, provider="azure", source="test")
    assert import_upload(settings, "p.jsonl.gz").row_count == 1
    assert not path.exists()
    with pytest.raises(ValueError, match="plain file name"):
        import_upload(settings, "../etc/passwd")


def test_pricing_actors_registered_on_pricing_queue(settings: Settings, tmp_path: Path) -> None:
    broker = StubBroker()
    actors = register_pricing_actors(broker, settings)
    assert {a.queue_name for a in actors.values()} == {"pricing"}
    actors["refresh_prices"].fn("gcp", False)  # not configured: logged, not raised


def test_a_price_missing_from_its_page_keeps_its_last_known_row(settings: Settings) -> None:
    (page,) = builtin_catalog().price_pages("upstash")

    def fetch(replaced: dict[str, str] | None = None) -> SnapshotResult:
        return refresh_provider(
            settings, "upstash", factory=lambda *_: page_fetcher("upstash", replaced)
        )

    first = fetch()
    moved = "## Pay as You Go — Pricing Details\n\n- **Commands:** $0.40 per 100K commands\n"
    second = fetch({page.url: moved})
    assert second.row_count == first.row_count
    with psycopg.connect(settings.database_url_sync) as conn:
        prices = dict(
            conn.execute(
                "SELECT sku, usd_per_unit FROM prices WHERE snapshot_id = %s", [second.snapshot_id]
            ).fetchall()
        )
        meta = conn.execute(
            "SELECT meta FROM price_snapshots WHERE id = %s", [second.snapshot_id]
        ).fetchone()
    assert prices["commands"] == Decimal("0.000004")
    assert meta is not None
    assert meta[0]["kept"] == first.row_count - 1
    assert len(meta[0]["problems"]) == len(page.prices) - 1


def test_a_page_with_no_prices_leaves_the_active_snapshot(settings: Settings) -> None:
    (page,) = builtin_catalog().price_pages("upstash")
    refresh_provider(settings, "upstash", factory=lambda *_: page_fetcher("upstash"))
    empty = {page.url: "# Pricing\n\nContact sales.\n"}
    with pytest.raises(FetchError):
        refresh_provider(settings, "upstash", factory=lambda *_: page_fetcher("upstash", empty))
    with psycopg.connect(settings.database_url_sync) as conn:
        found = conn.execute("SELECT status FROM price_snapshots ORDER BY started_at").fetchall()
    assert [s for (s,) in found] == ["active", "failed"]
