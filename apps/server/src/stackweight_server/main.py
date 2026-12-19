"""Application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from redis.asyncio import Redis

from stackweight_server import __version__
from stackweight_server.api.v1 import (
    agent_keys,
    auth,
    health,
    invites,
    mfa,
    oidc,
    orgs,
    projects,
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
from stackweight_server.logging import configure_logging
from stackweight_server.metrics import Metrics, MetricsMiddleware
from stackweight_server.middleware import RequestContextMiddleware
from stackweight_server.problems import install_problem_handlers
from stackweight_server.services.mailer import create_mailer
from stackweight_server.settings import Settings
from stackweight_server.state import AppServices

API_PREFIX = "/api/v1"
_OUTBOUND_TIMEOUT_SECONDS = 10.0


def create_app(
    settings: Settings | None = None, *, http_transport: httpx.AsyncBaseTransport | None = None
) -> FastAPI:
    """Build the FastAPI application.

    Args:
        settings: Configuration to use; read from the environment when omitted.
        http_transport: Transport for outgoing HTTP (the OpenID Connect provider). Tests pass a
            local fake; production uses the default network transport.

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
            mailer=create_mailer(settings),
        )
        try:
            yield
        finally:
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
    app.include_router(health.router)
    app.include_router(auth.router, prefix=API_PREFIX)
    app.include_router(mfa.router, prefix=API_PREFIX)
    app.include_router(oidc.router, prefix=API_PREFIX)
    app.include_router(orgs.router, prefix=API_PREFIX)
    app.include_router(invites.router, prefix=API_PREFIX)
    app.include_router(teams.router, prefix=API_PREFIX)
    app.include_router(projects.router, prefix=API_PREFIX)
    app.include_router(agent_keys.router, prefix=API_PREFIX)
    app.add_middleware(MetricsMiddleware, metrics=metrics)
    app.add_middleware(RequestContextMiddleware)
    return app
