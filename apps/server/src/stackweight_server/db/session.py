"""Async engine and session factory."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from stackweight_server.settings import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    """Create the async engine for the configured database."""
    return create_async_engine(
        settings.database_url_async,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=10,
        # A failed statement is logged without its values: they are stacks and password hashes.
        hide_parameters=True,
    )


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create the session factory; objects stay usable after commit."""
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency that yields one session per request.

    Handlers commit explicitly. Anything not committed is rolled back when the session closes.
    """
    factory: async_sessionmaker[AsyncSession] = request.app.state.services.sessionmaker
    async with factory() as session:
        yield session
