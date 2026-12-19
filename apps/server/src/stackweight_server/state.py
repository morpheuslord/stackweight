"""The collaborators one application instance holds, built at startup."""

from __future__ import annotations

from dataclasses import dataclass

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from stackweight_server.metrics import Metrics
from stackweight_server.settings import Settings


@dataclass(slots=True)
class AppServices:
    """Shared, long-lived collaborators. Request handlers get them through dependencies."""

    settings: Settings
    engine: AsyncEngine
    sessionmaker: async_sessionmaker[AsyncSession]
    redis: Redis
    metrics: Metrics
