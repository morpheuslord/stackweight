"""The scheduler process: enqueues price refreshes on the ``PRICING_REFRESH_CRON`` schedule.

``PRICING_SCHEDULES`` gives a provider a time of its own, or turns its schedule off.

Once an hour it also queues ``check_alerts``.

It only sends messages. It never imports the price fetchers or the job code, so it needs no
internet access and holds no provider credentials beyond knowing whether GCP is configured.

When it starts, it also queues a refresh for each scheduled provider that has no prices yet,
so a fresh installation prices stacks without waiting for the first nightly run, and for each
provider whose active snapshot was downloaded without a price list the catalog now reads (an
upgrade that adds one). For providers that do have prices it queues ``reprice_baselines``, so
baselines stored before those prices arrived are evaluated again. Last it queues
``refresh_history``, which does what an upgrade leaves to do.

Run it with ``python -m stackweight_server.jobs.scheduler``.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import structlog
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from stackweight.catalog import Catalog
from stackweight.providers import PRICED_PROVIDERS
from stackweight_server.jobs.broker import REPRICE_DELAY_MS, JobQueue, create_broker
from stackweight_server.logging import configure_logging
from stackweight_server.pricing.catalog_services import catalog_services
from stackweight_server.settings import Settings

REFRESH_JOB_ID = "refresh-prices"
ALERTS_JOB_ID = "check-alerts"

# A snapshot still building after this long is taken to have died with its worker.
BUILDING_GRACE = timedelta(hours=6)

_log = structlog.get_logger(__name__)

type Connect = Callable[[], psycopg.Connection[Any]]


def scheduled_providers(settings: Settings) -> list[str]:
    """Return the providers refreshed on schedule; GCP only with an API key."""
    without_key = {"gcp"} if settings.gcp_pricing_api_key is None else set()
    return [p for p in PRICED_PROVIDERS if p not in without_key]


def enqueue_refreshes(settings: Settings, queue: JobQueue, cron: str | None = None) -> list[str]:
    """Send one ``refresh_prices`` message per provider scheduled at ``cron``.

    Args:
        settings: The server's settings.
        queue: Where the messages go.
        cron: The schedule that fired; ``PRICING_REFRESH_CRON`` when omitted.

    Returns:
        The message ids.
    """
    fired = settings.pricing_refresh_cron if cron is None else cron
    return [
        queue.refresh_prices(provider)
        for provider in scheduled_providers(settings)
        if settings.pricing_cron(provider) == fired
    ]


def providers_without_prices(
    settings: Settings, conn: psycopg.Connection[Any], now: datetime | None = None
) -> list[str]:
    """Return the scheduled providers with no active snapshot and none building recently."""
    now = now or datetime.now(UTC)
    rows = conn.execute(
        "SELECT provider, status, started_at FROM price_snapshots "
        "WHERE status IN ('active', 'building')"
    ).fetchall()
    covered = {
        str(provider)
        for provider, status, started_at in rows
        if status == "active" or now - started_at < BUILDING_GRACE
    }
    return [p for p in scheduled_providers(settings) if p not in covered]


def providers_with_prices(conn: psycopg.Connection[Any]) -> list[str]:
    """Return the providers that have an active snapshot, sorted."""
    rows = conn.execute(
        "SELECT DISTINCT provider FROM price_snapshots WHERE status = 'active' ORDER BY provider"
    ).fetchall()
    return [str(provider) for (provider,) in rows]


def providers_missing_services(
    settings: Settings, conn: psycopg.Connection[Any], catalog: Catalog
) -> list[str]:
    """Return the scheduled providers whose active download lacks a service the catalog reads.

    Only downloads record the services they asked for; an imported snapshot is left alone.
    """
    rows = conn.execute(
        "SELECT provider, meta FROM price_snapshots WHERE status = 'active' AND source = 'fetch'"
    ).fetchall()
    out = []
    for provider, meta in rows:
        if provider not in scheduled_providers(settings):
            continue
        asked = (meta or {}).get("services")
        if isinstance(asked, list) and catalog_services(catalog, str(provider)) - set(asked):
            out.append(str(provider))
    return sorted(out)


def enqueue_missing_prices(
    settings: Settings,
    queue: JobQueue,
    connect: Connect | None = None,
    *,
    catalog: Catalog | None = None,
    attempts: int = 20,
    wait_seconds: float = 15.0,
) -> list[str]:
    """Queue a refresh for each provider without prices; return the providers refreshed.

    Providers whose active download lacks a service the catalog reads are refreshed too, and
    every provider with prices gets a ``reprice_baselines`` job. The database may still be
    starting or migrating when the scheduler starts, so a failed query is retried
    ``attempts`` times. If it never answers, nothing is queued and the nightly schedule still
    runs.
    """
    open_conn: Connect = connect or (lambda: psycopg.connect(settings.database_url_sync))
    for attempt in range(1, attempts + 1):
        try:
            with open_conn() as conn:
                missing = providers_without_prices(settings, conn)
                priced = providers_with_prices(conn)
                outdated = providers_missing_services(
                    settings, conn, catalog or Catalog.load_builtin()
                )
            break
        except psycopg.Error as exc:
            _log.warning("prices.startup_check_failed", attempt=attempt, error=str(exc)[:200])
            if attempt == attempts:
                return []
            time.sleep(wait_seconds)
    for provider in missing:
        queue.refresh_prices(provider)
        _log.info("prices.first_refresh_queued", provider=provider)
    for provider in outdated:
        queue.refresh_prices(provider)
        _log.info("prices.catalog_refresh_queued", provider=provider)
    for provider in priced:
        queue.reprice_baselines(provider)
    queue.refresh_history(delay_ms=REPRICE_DELAY_MS)
    return [*missing, *outdated]


def build_scheduler(settings: Settings, queue: JobQueue) -> BlockingScheduler:
    """Return a scheduler with the price refresh on ``pricing_refresh_cron`` and the alerts."""
    scheduler = BlockingScheduler(timezone="UTC")
    own = {settings.pricing_cron(provider) for provider in scheduled_providers(settings)}
    others = sorted(cron for cron in own if cron and cron != settings.pricing_refresh_cron)
    for number, cron in enumerate([settings.pricing_refresh_cron, *others]):
        scheduler.add_job(
            enqueue_refreshes,
            CronTrigger.from_crontab(cron, timezone="UTC"),
            args=[settings, queue, cron],
            id=REFRESH_JOB_ID if number == 0 else f"{REFRESH_JOB_ID}-{number}",
            coalesce=True,
            max_instances=1,
            misfire_grace_time=3600,
        )
    # Scans and price pulls look at the alerts themselves. This finds what only time brings,
    # such as prices that nobody could read for a week.
    scheduler.add_job(
        queue.check_alerts,
        CronTrigger(minute=17, timezone="UTC"),
        id=ALERTS_JOB_ID,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=3600,
    )
    return scheduler


def main() -> None:  # pragma: no cover - runs until stopped
    """Run the scheduler until the process is stopped."""
    settings = Settings()
    configure_logging(settings)
    queue = JobQueue(create_broker(settings))
    enqueue_missing_prices(settings, queue)
    build_scheduler(settings, queue).start()


if __name__ == "__main__":  # pragma: no cover
    main()
