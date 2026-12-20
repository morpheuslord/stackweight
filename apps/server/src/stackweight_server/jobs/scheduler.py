"""The scheduler process: enqueues price refreshes on the ``PRICING_REFRESH_CRON`` schedule.

It only sends messages. It never imports the price fetchers or the job code, so it needs no
internet access and holds no provider credentials beyond knowing whether GCP is configured.

Run it with ``python -m stackweight_server.jobs.scheduler``.
"""

from __future__ import annotations

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from stackweight_server.jobs.broker import JobQueue, create_broker
from stackweight_server.logging import configure_logging
from stackweight_server.settings import Settings

REFRESH_JOB_ID = "refresh-prices"


def scheduled_providers(settings: Settings) -> list[str]:
    """Return the providers refreshed on schedule; GCP only with an API key."""
    providers = ["aws", "azure"]
    if settings.gcp_pricing_api_key is not None:
        providers.append("gcp")
    return providers


def enqueue_refreshes(settings: Settings, queue: JobQueue) -> list[str]:
    """Send one ``refresh_prices`` message per scheduled provider; return the message ids."""
    return [queue.refresh_prices(provider) for provider in scheduled_providers(settings)]


def build_scheduler(settings: Settings, queue: JobQueue) -> BlockingScheduler:
    """Return a scheduler with the price refresh job on ``pricing_refresh_cron`` (UTC)."""
    scheduler = BlockingScheduler(timezone="UTC")
    scheduler.add_job(
        enqueue_refreshes,
        CronTrigger.from_crontab(settings.pricing_refresh_cron, timezone="UTC"),
        args=[settings, queue],
        id=REFRESH_JOB_ID,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=3600,
    )
    return scheduler


def main() -> None:  # pragma: no cover - runs until stopped
    """Run the scheduler until the process is stopped."""
    settings = Settings()
    configure_logging(settings)
    build_scheduler(settings, JobQueue(create_broker(settings))).start()


if __name__ == "__main__":  # pragma: no cover
    main()
