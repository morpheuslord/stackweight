from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from dramatiq.brokers.stub import StubBroker
from pydantic import SecretStr

from stackweight.pricing.fetchers import AwsBulkFetcher, AzureRetailFetcher, GcpCatalogFetcher
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import write_snapshot
from stackweight_server.jobs.pricing_job import (
    PricingNotConfigured,
    build_fetcher,
    import_upload,
    refresh_provider,
    register_pricing_actors,
)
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
