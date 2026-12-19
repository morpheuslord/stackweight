"""Application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis

from stackweight_server import __version__
from stackweight_server.api.v1 import auth, health
from stackweight_server.auth.passwords import PasswordService
from stackweight_server.auth.ratelimit import RateLimiter
from stackweight_server.auth.sessions import SessionStore
from stackweight_server.db.migrate import upgrade_async
from stackweight_server.db.session import create_engine, create_sessionmaker
from stackweight_server.logging import configure_logging
from stackweight_server.metrics import Metrics, MetricsMiddleware
from stackweight_server.middleware import RequestContextMiddleware
from stackweight_server.problems import install_problem_handlers
from stackweight_server.settings import Settings
from stackweight_server.state import AppServices

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI application.

    Args:
        settings: Configuration to use; read from the environment when omitted.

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
        app.state.services = AppServices(
            settings=settings,
            engine=engine,
            sessionmaker=create_sessionmaker(engine),
            redis=redis,
            metrics=metrics,
            passwords=passwords,
            sessions=SessionStore(redis, settings),
            rate_limiter=RateLimiter(redis),
        )
        try:
            yield
        finally:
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
    app.include_router(health.router)
    app.include_router(auth.router, prefix=API_PREFIX)
    app.add_middleware(MetricsMiddleware, metrics=metrics)
    app.add_middleware(RequestContextMiddleware)
    return app
