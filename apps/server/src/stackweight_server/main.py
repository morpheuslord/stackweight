"""Application factory."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from concurrent.futures import Executor, ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress

import dramatiq
import httpx
from fastapi import FastAPI
from redis.asyncio import Redis

from stackweight_server import __version__
from stackweight_server.alerts.outbound import Outbound
from stackweight_server.alerts.send import run_sender
from stackweight_server.api.v1 import (
    admin,
    agent_keys,
    agent_scans,
    ai,
    alerts,
    auth,
    benchmarks,
    branches,
    catalog,
    cloud_identity,
    definitions,
    deployments,
    device,
    health,
    history,
    invites,
    load_versions,
    mfa,
    oidc,
    orgs,
    own_prices,
    pricing,
    projects,
    scans,
    scenarios,
    security,
    teams,
)
from stackweight_server.auth.crypto import SecretBox
from stackweight_server.auth.mfa import MfaChallenges
from stackweight_server.auth.oidc import OidcService
from stackweight_server.auth.passwords import PasswordService
from stackweight_server.auth.ratelimit import RateLimiter
from stackweight_server.auth.sessions import SessionStore
from stackweight_server.db.migrate import upgrade_async
from stackweight_server.db.session import create_engine, create_sessionmaker
from stackweight_server.evaluation.evaluator import ScenarioEvaluator
from stackweight_server.evaluation.turns import Turns
from stackweight_server.evaluation.worker import EvaluationPool, process_pool
from stackweight_server.jobs.broker import JobQueue, create_broker
from stackweight_server.jobs.events import JobEvents
from stackweight_server.jobs.lost import run_watch
from stackweight_server.jobs.runtime import default_evaluator
from stackweight_server.logging import configure_logging
from stackweight_server.metrics import Metrics, MetricsMiddleware
from stackweight_server.middleware import BodyLimitMiddleware, RequestContextMiddleware
from stackweight_server.openapi import install_openapi
from stackweight_server.problems import install_problem_handlers
from stackweight_server.services.mailer import create_mailer
from stackweight_server.settings import Settings
from stackweight_server.state import AppServices

API_PREFIX = "/api/v1"
_OUTBOUND_TIMEOUT_SECONDS = 10.0


def create_app(
    settings: Settings | None = None,
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
    broker: dramatiq.Broker | None = None,
    evaluator: ScenarioEvaluator | None = None,
) -> FastAPI:
    """Build the FastAPI application.

    Args:
        settings: Configuration to use; read from the environment when omitted.
        http_transport: Transport for outgoing HTTP (the OpenID Connect provider). Tests pass a
            local fake; production uses the default network transport.
        broker: Job broker; a Redis broker on ``redis_url`` when omitted. Tests pass a stub.
        evaluator: Evaluation engine; the built-in catalog over the price table when omitted.

    Returns:
        The application. Connections open in its lifespan, not here.
    """
    settings = settings or Settings()
    configure_logging(settings)
    metrics = Metrics()
    passwords = PasswordService()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if settings.migrate_on_start:
            await upgrade_async(settings.database_url_async)
        engine = create_engine(settings)
        redis = Redis.from_url(str(settings.redis_url), decode_responses=False)
        http = httpx.AsyncClient(
            transport=http_transport, timeout=_OUTBOUND_TIMEOUT_SECONDS, follow_redirects=False
        )
        workers = settings.eval_workers or os.cpu_count() or 1
        executor: Executor
        if evaluator is None and settings.eval_processes:
            executor = process_pool(settings)
        else:
            executor = ThreadPoolExecutor(
                max_workers=workers,
                thread_name_prefix="sw-eval",
            )
        app.state.services = AppServices(
            settings=settings,
            engine=engine,
            sessionmaker=create_sessionmaker(engine),
            redis=redis,
            metrics=metrics,
            passwords=passwords,
            sessions=SessionStore(redis, settings),
            rate_limiter=RateLimiter(redis),
            secret_box=SecretBox(settings.fernet_keys),
            mfa=MfaChallenges(redis, settings.mfa_token_minutes * 60),
            http=http,
            oidc=OidcService(settings, redis, http) if settings.oidc_enabled else None,
            mailer=create_mailer(settings, http),
            outbound=Outbound(http_transport),
            jobs=JobQueue(broker or create_broker(settings)),
            events=JobEvents(redis, settings.events_retention_hours * 3600),
            evaluator=evaluator or default_evaluator(settings),
            eval_executor=executor,
            eval_turns=Turns(workers),
        )
        every = settings.alerts_poll_seconds
        beside = [
            asyncio.create_task(run_watch(app.state.services.sessionmaker, app.state.services.jobs))
        ]
        if every:
            beside.append(asyncio.create_task(run_sender(app.state.services, every)))
        try:
            yield
        finally:
            for task in beside:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            executor.shutdown(
                wait=isinstance(executor, ProcessPoolExecutor | EvaluationPool), cancel_futures=True
            )
            await http.aclose()
            await redis.aclose()
            await engine.dispose()

    app = FastAPI(
        title="Stackweight",
        version=__version__,
        lifespan=lifespan,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
    )
    install_problem_handlers(app)
    install_openapi(app)
    app.include_router(health.router)
    app.include_router(auth.router, prefix=API_PREFIX)
    app.include_router(mfa.router, prefix=API_PREFIX)
    app.include_router(oidc.router, prefix=API_PREFIX)
    app.include_router(orgs.router, prefix=API_PREFIX)
    app.include_router(invites.router, prefix=API_PREFIX)
    app.include_router(teams.router, prefix=API_PREFIX)
    app.include_router(projects.router, prefix=API_PREFIX)
    app.include_router(agent_keys.router, prefix=API_PREFIX)
    app.include_router(agent_scans.router, prefix=API_PREFIX)
    app.include_router(device.router, prefix=API_PREFIX)
    app.include_router(scans.router, prefix=API_PREFIX)
    app.include_router(history.router, prefix=API_PREFIX)
    app.include_router(branches.router, prefix=API_PREFIX)
    app.include_router(deployments.router, prefix=API_PREFIX)
    app.include_router(load_versions.router, prefix=API_PREFIX)
    app.include_router(alerts.router, prefix=API_PREFIX)
    app.include_router(scenarios.router, prefix=API_PREFIX)
    app.include_router(security.router, prefix=API_PREFIX)
    app.include_router(cloud_identity.router, prefix=API_PREFIX)
    app.include_router(definitions.router, prefix=API_PREFIX)
    app.include_router(benchmarks.router, prefix=API_PREFIX)
    app.include_router(catalog.router, prefix=API_PREFIX)
    app.include_router(pricing.router, prefix=API_PREFIX)
    app.include_router(own_prices.router, prefix=API_PREFIX)
    app.include_router(admin.router, prefix=API_PREFIX)
    app.include_router(ai.router, prefix=API_PREFIX)
    app.add_middleware(BodyLimitMiddleware, settings=settings)
    app.add_middleware(MetricsMiddleware, metrics=metrics)
    app.add_middleware(RequestContextMiddleware)
    return app
