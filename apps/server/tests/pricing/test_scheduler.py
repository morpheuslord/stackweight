import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import dramatiq
import psycopg
import pytest
from dramatiq.brokers.stub import StubBroker
from psycopg.types.json import Jsonb
from pydantic import SecretStr, ValidationError

from stackweight.catalog import Catalog
from stackweight.providers import CLOUDS, PRICED_PROVIDERS
from stackweight_server.jobs.broker import PRICING_QUEUE, JobQueue
from stackweight_server.jobs.scheduler import (
    BUILDING_GRACE,
    REFRESH_JOB_ID,
    build_scheduler,
    enqueue_missing_prices,
    enqueue_refreshes,
    providers_missing_services,
    providers_without_prices,
    scheduled_providers,
)
from stackweight_server.pricing.catalog_services import catalog_services
from stackweight_server.settings import Settings

PLATFORMS = [p for p in PRICED_PROVIDERS if p not in CLOUDS]
WITHOUT_KEY = ["aws", "azure", *PLATFORMS]


def _refreshes(providers: list[str]) -> list[tuple[str, tuple[object, ...]]]:
    return [("refresh_prices", (p, False)) for p in providers]


def test_scheduler_enqueues_only(settings: Settings) -> None:
    broker = StubBroker()
    queue = JobQueue(broker)
    enqueue_refreshes(settings, queue)
    pending = [dramatiq.Message.decode(m) for m in list(broker.queues[PRICING_QUEUE].queue)]
    assert [(m.actor_name, m.args) for m in pending] == _refreshes(WITHOUT_KEY)
    code = (
        "import sys, stackweight_server.jobs.scheduler\n"
        "print(sorted(m for m in sys.modules if 'fetchers' in m or 'pricing_job' in m))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60
    )
    assert out.stdout.strip() == "[]"


def test_gcp_scheduled_only_with_key(settings: Settings) -> None:
    assert scheduled_providers(settings) == WITHOUT_KEY
    keyed = settings.model_copy(update={"gcp_pricing_api_key": SecretStr("k")})
    assert scheduled_providers(keyed) == list(PRICED_PROVIDERS)


def test_build_scheduler_uses_cron(settings: Settings) -> None:
    custom = settings.model_copy(update={"pricing_refresh_cron": "30 4 * * 1"})
    scheduler = build_scheduler(custom, JobQueue(StubBroker()))
    job = scheduler.get_job(REFRESH_JOB_ID)
    assert job is not None
    fields = {f.name: str(f) for f in job.trigger.fields}
    assert fields["hour"] == "4" and fields["minute"] == "30" and fields["day_of_week"] == "1"


def _queued(broker: StubBroker) -> list[tuple[str, tuple[object, ...]]]:
    return [
        (m.actor_name, m.args)
        for m in (dramatiq.Message.decode(raw) for raw in list(broker.queues[PRICING_QUEUE].queue))
    ]


def test_a_provider_can_have_a_schedule_of_its_own_or_none(settings: Settings) -> None:
    update = {"pricing_schedules": {"azure": "0 5 * * 0", "vercel": "off"}}
    custom = settings.model_copy(update=update)
    broker = StubBroker()
    broker.declare_queue(PRICING_QUEUE)
    scheduler = build_scheduler(custom, JobQueue(broker))
    own = scheduler.get_job(f"{REFRESH_JOB_ID}-1")
    assert own is not None
    own.func(*own.args)
    assert [args[0] for _, args in _queued(broker)] == ["azure"]
    usual = scheduler.get_job(REFRESH_JOB_ID)
    usual.func(*usual.args)
    pulled = [args[0] for _, args in _queued(broker)][1:]
    assert pulled == [p for p in WITHOUT_KEY if p not in {"azure", "vercel"}]


@pytest.mark.parametrize("wrong", [{"oracle": "0 5 * * 0"}, {"aws": "at noon"}])
def test_a_schedule_that_cannot_be_kept_is_refused(
    settings: Settings, wrong: dict[str, str]
) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({**settings.model_dump(), "pricing_schedules": wrong})


def _snapshot(conn: psycopg.Connection[Any], provider: str, status: str, started: datetime) -> None:
    conn.execute(
        "INSERT INTO price_snapshots (id, provider, status, source, started_at, row_count, meta) "
        "VALUES (%s, %s, %s, 'fetch', %s, 0, '{}'::jsonb)",
        [uuid.uuid4(), provider, status, started],
    )


def test_fresh_install_queues_a_refresh_for_every_provider(settings: Settings) -> None:
    broker = StubBroker()
    queued = enqueue_missing_prices(settings, JobQueue(broker))
    assert queued == WITHOUT_KEY
    assert _queued(broker) == _refreshes(WITHOUT_KEY)


def test_providers_with_prices_or_a_recent_build_are_skipped(settings: Settings) -> None:
    now = datetime.now(UTC)
    with psycopg.connect(settings.database_url_sync, autocommit=True) as conn:
        _snapshot(conn, "aws", "active", now - timedelta(days=3))
        _snapshot(conn, "azure", "building", now - timedelta(minutes=20))
        assert providers_without_prices(settings, conn, now) == PLATFORMS
        # A build that started long ago died with its worker, so azure is fetched again.
        later = providers_without_prices(settings, conn, now + BUILDING_GRACE)
        assert later == ["azure", *PLATFORMS]


def test_unreachable_database_queues_nothing(settings: Settings) -> None:
    def refuse() -> psycopg.Connection[Any]:
        raise psycopg.OperationalError("connection refused")

    broker = StubBroker()
    assert (
        enqueue_missing_prices(settings, JobQueue(broker), refuse, attempts=2, wait_seconds=0) == []
    )
    assert _queued(broker) == []


def _delayed(broker: StubBroker) -> list[tuple[str, tuple[object, ...]]]:
    return [
        (m.actor_name, m.args)
        for m in (dramatiq.Message.decode(raw) for raw in list(broker.queues["default.DQ"].queue))
    ]


def _download(conn: psycopg.Connection[Any], provider: str, services: list[str]) -> None:
    conn.execute(
        "INSERT INTO price_snapshots (id, provider, status, source, started_at, row_count, meta) "
        "VALUES (%s, %s, 'active', 'fetch', now(), 0, %s)",
        [uuid.uuid4(), provider, Jsonb({"services": services})],
    )


def test_providers_with_prices_get_their_baselines_repriced(settings: Settings) -> None:
    catalog = Catalog.load_builtin()
    with psycopg.connect(settings.database_url_sync, autocommit=True) as conn:
        _download(conn, "aws", sorted(catalog_services(catalog, "aws")))
    broker = StubBroker()
    assert enqueue_missing_prices(settings, JobQueue(broker), catalog=catalog) == WITHOUT_KEY[1:]
    assert _queued(broker) == _refreshes(WITHOUT_KEY[1:])
    assert _delayed(broker) == [("reprice_baselines", ("aws",)), ("refresh_history", ())]


def test_a_download_missing_a_catalog_service_is_refreshed(settings: Settings) -> None:
    catalog = Catalog.load_builtin()
    with psycopg.connect(settings.database_url_sync, autocommit=True) as conn:
        _download(conn, "aws", ["AmazonEC2"])
        _snapshot(conn, "azure", "active", datetime.now(UTC))  # imported: no service list
        assert providers_missing_services(settings, conn, catalog) == ["aws"]
    broker = StubBroker()
    refreshed = enqueue_missing_prices(settings, JobQueue(broker), catalog=catalog)
    assert sorted(refreshed) == sorted(["aws", *PLATFORMS])
