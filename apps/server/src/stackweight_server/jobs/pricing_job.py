"""Price refresh and import jobs, run only by the pricing worker on the ``pricing`` queue.

This is the only server module that imports the price fetchers, and the pricing worker is
the only process with internet access. The scheduler and the API enqueue these jobs by name
through :class:`~stackweight_server.jobs.broker.JobQueue` without importing this module.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable

import dramatiq
import httpx
import structlog

from stackweight.pricing.fetchers import (
    AwsBulkFetcher,
    AzureRetailFetcher,
    GcpCatalogFetcher,
    PageFetcher,
)
from stackweight.pricing.fetchers.base import PriceFetcher, build_client
from stackweight.providers import PRICED_PROVIDERS
from stackweight_server.jobs.broker import PRICING_QUEUE, PRICING_TIME_LIMIT_MS, JobQueue
from stackweight_server.jobs.runtime import builtin_catalog
from stackweight_server.pricing.regions import regions_limit
from stackweight_server.pricing.snapshot_service import (
    SnapshotRejected,
    SnapshotResult,
    SnapshotService,
    catalog_services,
)
from stackweight_server.settings import Settings

_log = structlog.get_logger(__name__)

type FetcherFactory = Callable[[str, Settings, httpx.Client], PriceFetcher]


class PricingNotConfigured(Exception):
    """A provider cannot be refreshed with the current settings."""


def build_fetcher(provider: str, settings: Settings, client: httpx.Client) -> PriceFetcher:
    """Return the fetcher for ``provider``.

    Raises:
        PricingNotConfigured: GCP without ``GCP_PRICING_API_KEY``, or an unknown provider.
    """
    if provider == "aws":
        return AwsBulkFetcher(client)
    if provider == "azure":
        return AzureRetailFetcher(client)
    if provider == "gcp":
        if settings.gcp_pricing_api_key is None:
            msg = "GCP prices need GCP_PRICING_API_KEY"
            raise PricingNotConfigured(msg)
        return GcpCatalogFetcher(client, settings.gcp_pricing_api_key.get_secret_value())
    if provider in PRICED_PROVIDERS:
        return PageFetcher(provider, builtin_catalog().price_pages(provider), client)
    msg = f"unknown provider {provider[:20]!r}"
    raise PricingNotConfigured(msg)


def refresh_provider(
    settings: Settings,
    provider: str,
    *,
    force: bool = False,
    factory: FetcherFactory = build_fetcher,
    service: SnapshotService | None = None,
) -> SnapshotResult:
    """Download and activate one provider's prices for the services the catalog reads."""
    loader = service or SnapshotService(
        settings.database_url_sync, keep=settings.pricing_keep_snapshots
    )
    limit = regions_limit(settings, provider)
    regions = set(limit) if limit is not None else None
    services = catalog_services(builtin_catalog(), provider)
    with build_client() as client:
        fetcher = factory(provider, settings, client)
        result = loader.refresh(provider, fetcher, services=services, regions=regions, force=force)
    for problem in getattr(fetcher, "problems", ()):
        _log.warning("pricing_refresh_incomplete", provider=provider, problem=problem)
    return result


def import_upload(
    settings: Settings,
    file_name: str,
    *,
    force: bool = False,
    service: SnapshotService | None = None,
) -> SnapshotResult:
    """Import a snapshot file from the upload directory and delete it afterwards.

    Raises:
        ValueError: ``file_name`` is not a plain file name.
    """
    if "/" in file_name or "\\" in file_name or file_name.startswith("."):
        msg = "the snapshot file name must be a plain file name"
        raise ValueError(msg)
    loader = service or SnapshotService(
        settings.database_url_sync, keep=settings.pricing_keep_snapshots
    )
    path = settings.upload_dir / file_name
    try:
        return loader.import_file(path, force=force)
    finally:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()


def register_pricing_actors(
    broker: dramatiq.Broker, settings: Settings
) -> dict[str, dramatiq.Actor[..., None]]:
    """Declare ``refresh_prices`` and ``import_prices`` on ``broker``.

    After a snapshot becomes active, a ``reprice_baselines`` job is queued for its provider,
    so stored baselines priced with older prices (or none) are evaluated again.
    """
    queue = JobQueue(broker)

    def run(name: str, job: Callable[[], SnapshotResult]) -> None:
        started = time.perf_counter()
        try:
            result = job()
            queue.reprice_baselines(result.provider)
        except (SnapshotRejected, PricingNotConfigured) as exc:
            # Not worth a retry: the same input fails the same way.
            _log.warning("pricing_job_refused", job=name, error_type=type(exc).__name__)
        finally:
            _log.info("pricing_job_finished", job=name, seconds=time.perf_counter() - started)

    def refresh_prices(provider: str, force: bool) -> None:
        run("refresh_prices", lambda: refresh_provider(settings, provider, force=force))

    def import_prices(file_name: str, force: bool) -> None:
        run("import_prices", lambda: import_upload(settings, file_name, force=force))

    return {
        "refresh_prices": dramatiq.actor(
            actor_name="refresh_prices",
            queue_name=PRICING_QUEUE,
            broker=broker,
            time_limit=PRICING_TIME_LIMIT_MS,
        )(refresh_prices),
        "import_prices": dramatiq.actor(
            actor_name="import_prices",
            queue_name=PRICING_QUEUE,
            broker=broker,
            time_limit=PRICING_TIME_LIMIT_MS,
        )(import_prices),
    }
