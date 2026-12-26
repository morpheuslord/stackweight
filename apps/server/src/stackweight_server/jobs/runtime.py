"""What a background job needs: settings, the database, events, the queue and the engine."""

from __future__ import annotations

import functools
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight_server.evaluation.evaluator import CoreScenarioEvaluator, ScenarioEvaluator
from stackweight_server.jobs.broker import JobQueue
from stackweight_server.jobs.events import JobEvents
from stackweight_server.metrics import Metrics
from stackweight_server.pricing.pg_source import PgPriceSource
from stackweight_server.settings import Settings

if TYPE_CHECKING:
    from stackweight_server.state import AppServices


@functools.cache
def builtin_catalog() -> Catalog:
    """Return the catalog shipped with the core package, loaded once per process."""
    return Catalog.load_builtin()


@functools.cache
def builtin_benchmarks() -> LibraryBenchmarks:
    """Return the benchmark library shipped with the core package, loaded once per process."""
    return LibraryBenchmarks.load_builtin()


def default_evaluator(settings: Settings) -> ScenarioEvaluator:
    """Return the evaluator for this server.

    The core evaluator over the built-in catalog, the price table and the built-in benchmark
    library; project benchmark entries are layered over the library per evaluation.
    """
    return CoreScenarioEvaluator(
        builtin_catalog(), PgPriceSource(settings.database_url_sync), builtin_benchmarks()
    )


def upload_path(settings: Settings, scan_id: object) -> Path:
    """Return where the uploaded archive of a scan is kept until it is parsed."""
    return settings.upload_dir / f"{scan_id}.zip"


@dataclass(slots=True)
class JobRuntime:
    """Collaborators shared by the jobs of one worker process (or one test).

    Attributes:
        settings: Configuration.
        sessionmaker: Database sessions.
        events: Scan progress events.
        queue: Sends follow-up jobs.
        evaluator: The evaluation engine.
        redis: Redis client.
        metrics: Where job durations are recorded, when the process exposes metrics.
    """

    settings: Settings
    sessionmaker: async_sessionmaker[AsyncSession]
    events: JobEvents
    queue: JobQueue
    evaluator: ScenarioEvaluator
    redis: Redis
    metrics: Metrics | None = None

    @classmethod
    def from_services(cls, services: AppServices) -> JobRuntime:
        """Build a runtime over an application's services (tests and inline runs)."""
        return cls(
            settings=services.settings,
            sessionmaker=services.sessionmaker,
            events=services.events,
            queue=services.jobs,
            evaluator=services.evaluator,
            redis=services.redis,
            metrics=services.metrics,
        )

    @classmethod
    @asynccontextmanager
    async def open(
        cls, settings: Settings, queue: JobQueue, evaluator: ScenarioEvaluator
    ) -> AsyncIterator[JobRuntime]:
        """Open connections for one job run and close them afterwards.

        Each job runs in its own event loop, so connections are not shared between runs.
        """
        engine = create_async_engine(
            settings.database_url_async, poolclass=NullPool, hide_parameters=True
        )
        redis = Redis.from_url(str(settings.redis_url), decode_responses=False)
        try:
            yield cls(
                settings=settings,
                sessionmaker=async_sessionmaker(engine, expire_on_commit=False),
                events=JobEvents(redis, settings.events_retention_hours * 3600),
                queue=queue,
                evaluator=evaluator,
                redis=redis,
            )
        finally:
            await redis.aclose()
            await engine.dispose()
