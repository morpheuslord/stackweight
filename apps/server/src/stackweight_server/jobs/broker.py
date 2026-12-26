"""The Dramatiq broker and the queue the API uses to start background jobs.

Queues:

- ``default``: ``parse_upload``, ``evaluate_scenario``, ``reprice_baselines``,
  ``compare_scan``, ``compute_change``, ``refresh_project``, ``refresh_history``,
  ``check_alerts``. Served by the parse and evaluation workers, which have no internet access.
- ``pricing``: ``refresh_prices``, ``import_prices``. Served only by the pricing worker.

The API and the scheduler send messages by actor name through :class:`JobQueue`, so neither
imports the job code (or the price fetchers) to enqueue work.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Final, cast

import dramatiq
from dramatiq.brokers.redis import RedisBroker
from dramatiq.common import dq_name
from dramatiq.middleware import AgeLimit, Middleware, Retries, TimeLimit
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy.exc import DBAPIError, OperationalError

from stackweight_server.settings import Settings

DEFAULT_QUEUE: Final = "default"
PRICING_QUEUE: Final = "pricing"
QUEUES: Final = (DEFAULT_QUEUE, PRICING_QUEUE)

MAX_RETRIES: Final = 2
MAX_MESSAGE_AGE_MS: Final = 24 * 3600 * 1000
DEFAULT_TIME_LIMIT_MS: Final = 600_000
PRICING_TIME_LIMIT_MS: Final = 6 * 3600 * 1000
REPRICE_DELAY_MS: Final = 60_000
"""Delay before baselines are repriced: longer than the price source's snapshot cache (30 s)."""
MAINTENANCE_CHANCE: Final = 50_000
"""How many of a million queue commands also look for the jobs of a worker that died. With
Dramatiq's own 1,000, an idle server of two workers got to it after twenty minutes or more."""

#: Errors worth a retry: the database or Redis was briefly unreachable. Anything else is a
#: problem with the input or the code, and a retry would fail the same way.
TRANSIENT_ERRORS: Final = (
    OperationalError,
    RedisConnectionError,
    RedisTimeoutError,
    ConnectionError,
    TimeoutError,
)


def is_transient(error: BaseException) -> bool:
    """Return whether a job that raised ``error`` should be retried."""
    if isinstance(error, DBAPIError) and not isinstance(error, OperationalError):
        return bool(error.connection_invalidated)
    return isinstance(error, TRANSIENT_ERRORS)


def retry_when(retries: int, error: BaseException) -> bool:
    """Dramatiq retry policy: transient errors only, at most ``MAX_RETRIES`` times."""
    return retries <= MAX_RETRIES and is_transient(error)


def job_middleware() -> list[Middleware]:
    """Return the middleware every broker uses: time and age limits and retries."""
    return [
        AgeLimit(max_age=MAX_MESSAGE_AGE_MS),
        TimeLimit(time_limit=DEFAULT_TIME_LIMIT_MS),
        Retries(
            max_retries=MAX_RETRIES, min_backoff=1000, max_backoff=30_000, retry_when=retry_when
        ),
    ]


def create_broker(settings: Settings) -> dramatiq.Broker:
    """Return a Redis broker for the configured Redis, with the job middleware."""
    broker = RedisBroker(  # type: ignore[no-untyped-call]
        url=str(settings.redis_url),
        middleware=job_middleware(),
        maintenance_chance=MAINTENANCE_CHANCE,
    )
    for queue in QUEUES:
        broker.declare_queue(queue)
    return broker


@dataclass(frozen=True, slots=True)
class Pending:
    """What the messages in the queue are about.

    Attributes:
        waiting: Jobs that no worker has taken yet.
        taken: Jobs that a worker has taken: it works on them or is about to. A worker whose
            connection to Redis broke in the moment it took them doesn't know of them any more.
    """

    waiting: frozenset[str]
    taken: frozenset[str]


class JobQueue:
    """Sends job messages by actor name.

    Args:
        broker: The broker to send through. Its queues are declared here.
    """

    def __init__(self, broker: dramatiq.Broker) -> None:
        """Keep the broker and make sure both queues exist."""
        self.broker = broker
        for queue in QUEUES:
            if queue not in broker.get_declared_queues():
                broker.declare_queue(queue)

    def pending(self) -> Pending | None:
        """Return the first argument of every job that waits, runs or is to be tried again.

        ``None`` when the broker cannot tell, which only a broker made for tests can't.
        """
        if not isinstance(self.broker, RedisBroker):
            return None
        waiting: set[str] = set()
        taken: set[str] = set()
        for queue in (DEFAULT_QUEUE, dq_name(DEFAULT_QUEUE)):
            key = f"{self.broker.namespace}:{queue}"
            # Every message stays in the hash until the worker is done with it.
            kept = cast("dict[bytes, bytes]", self.broker.client.hgetall(f"{key}.msgs"))
            line = set(cast("list[bytes]", self.broker.client.lrange(key, 0, -1)))
            for message_id, raw in kept.items():
                args = dramatiq.Message.decode(raw).args
                (waiting if message_id in line else taken).update(str(a) for a in args[:1])
        return Pending(frozenset(waiting), frozenset(taken))

    def _send(self, queue: str, actor: str, *args: object, delay_ms: int | None = None) -> str:
        message: dramatiq.Message[object] = dramatiq.Message(
            queue_name=queue, actor_name=actor, args=args, kwargs={}, options={}
        )
        self.broker.enqueue(message, delay=delay_ms)
        return message.message_id

    def parse_upload(self, scan_id: uuid.UUID) -> str:
        """Queue the parse of an uploaded archive; return the message id."""
        return self._send(DEFAULT_QUEUE, "parse_upload", str(scan_id))

    def evaluate_scenario(self, scenario_id: uuid.UUID, *, with_sweep: bool) -> str:
        """Queue the evaluation of a saved scenario; return the message id."""
        return self._send(DEFAULT_QUEUE, "evaluate_scenario", str(scenario_id), with_sweep)

    def reprice_baselines(self, provider: str, *, delay_ms: int = REPRICE_DELAY_MS) -> str:
        """Queue the re-evaluation of baselines priced with an older ``provider`` snapshot."""
        return self._send(DEFAULT_QUEUE, "reprice_baselines", provider, delay_ms=delay_ms)

    def compare_scan(self, scan_id: uuid.UUID) -> str:
        """Queue the comparison of a scan with the one before it."""
        return self._send(DEFAULT_QUEUE, "compare_scan", str(scan_id))

    def compute_change(self, change_id: uuid.UUID) -> str:
        """Queue a comparison somebody asked for."""
        return self._send(DEFAULT_QUEUE, "compute_change", str(change_id))

    def refresh_project(self, project_id: uuid.UUID) -> str:
        """Queue the evaluation of a project's watched scans under what it is set to now."""
        return self._send(DEFAULT_QUEUE, "refresh_project", str(project_id))

    def refresh_history(self, *, delay_ms: int | None = None) -> str:
        """Queue what an upgrade leaves to do: see :mod:`stackweight_server.jobs.history_job`."""
        return self._send(DEFAULT_QUEUE, "refresh_history", delay_ms=delay_ms)

    def check_alerts(self) -> str:
        """Queue a look at every project's alerts."""
        return self._send(DEFAULT_QUEUE, "check_alerts")

    def refresh_prices(self, provider: str, *, force: bool = False) -> str:
        """Queue a price refresh for one provider; return the message id."""
        return self._send(PRICING_QUEUE, "refresh_prices", provider, force)

    def import_prices(self, file_name: str, *, force: bool = False) -> str:
        """Queue the import of a snapshot file in the upload directory."""
        return self._send(PRICING_QUEUE, "import_prices", file_name, force)
