import subprocess
import sys

import dramatiq
from dramatiq.brokers.stub import StubBroker
from pydantic import SecretStr

from stackweight_server.jobs.broker import PRICING_QUEUE, JobQueue
from stackweight_server.jobs.scheduler import (
    REFRESH_JOB_ID,
    build_scheduler,
    enqueue_refreshes,
    scheduled_providers,
)
from stackweight_server.settings import Settings


def test_scheduler_enqueues_only(settings: Settings) -> None:
    broker = StubBroker()
    queue = JobQueue(broker)
    enqueue_refreshes(settings, queue)
    pending = [dramatiq.Message.decode(m) for m in list(broker.queues[PRICING_QUEUE].queue)]
    assert [(m.actor_name, m.args) for m in pending] == [
        ("refresh_prices", ("aws", False)),
        ("refresh_prices", ("azure", False)),
    ]
    code = (
        "import sys, stackweight_server.jobs.scheduler\n"
        "print(sorted(m for m in sys.modules if 'fetchers' in m or 'pricing_job' in m))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60
    )
    assert out.stdout.strip() == "[]"


def test_gcp_scheduled_only_with_key(settings: Settings) -> None:
    assert scheduled_providers(settings) == ["aws", "azure"]
    keyed = settings.model_copy(update={"gcp_pricing_api_key": SecretStr("k")})
    assert scheduled_providers(keyed) == ["aws", "azure", "gcp"]


def test_build_scheduler_uses_cron(settings: Settings) -> None:
    custom = settings.model_copy(update={"pricing_refresh_cron": "30 4 * * 1"})
    scheduler = build_scheduler(custom, JobQueue(StubBroker()))
    job = scheduler.get_job(REFRESH_JOB_ID)
    assert job is not None
    fields = {f.name: str(f) for f in job.trigger.fields}
    assert fields["hour"] == "4" and fields["minute"] == "30" and fields["day_of_week"] == "1"
