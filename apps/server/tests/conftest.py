"""Shared fixtures: PostgreSQL and Redis containers, a fresh database per test, the app."""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import asyncpg
import pytest
from cryptography.fernet import Fernet
from dramatiq.brokers.stub import StubBroker
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from stackweight_server.db.migrate import upgrade
from stackweight_server.main import create_app
from stackweight_server.settings import Settings

# The reaper container would need another image pull; fixtures stop their own containers.
os.environ.setdefault("TESTCONTAINERS_RYUK_DISABLED", "true")

POSTGRES_IMAGE = os.environ.get("STACKWEIGHT_TEST_POSTGRES", "postgres:19-alpine")
REDIS_IMAGE = "redis:8-alpine"
TEMPLATE_DB = "sw_template"
BASE_URL = "https://sw.test"


@pytest.fixture(scope="session")
def postgres_container() -> Iterator[PostgresContainer]:
    # Nothing here outlives the container, so it need not wait for the disk.
    server = PostgresContainer(POSTGRES_IMAGE, driver=None).with_command(
        "postgres -c fsync=off -c synchronous_commit=off -c full_page_writes=off"
    )
    with server as pg:
        yield pg


@pytest.fixture(scope="session")
def redis_container() -> Iterator[RedisContainer]:
    with RedisContainer(REDIS_IMAGE) as redis:
        yield redis


def _pg_url(pg: PostgresContainer, database: str, driver: str = "postgresql") -> str:
    host = pg.get_container_host_ip()
    port = pg.get_exposed_port(5432)
    return f"{driver}://{pg.username}:{pg.password}@{host}:{port}/{database}"


async def _admin(pg: PostgresContainer, sql: str) -> None:
    conn = await asyncpg.connect(_pg_url(pg, pg.dbname))
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def template_database(postgres_container: PostgresContainer) -> str:
    """A migrated database that each test clones."""
    asyncio.run(_admin(postgres_container, f"CREATE DATABASE {TEMPLATE_DB}"))
    upgrade(_pg_url(postgres_container, TEMPLATE_DB, "postgresql+asyncpg"))
    return TEMPLATE_DB


@pytest.fixture
async def empty_database_url(postgres_container: PostgresContainer) -> AsyncIterator[str]:
    """A new database with no tables, for migration tests."""
    name = f"t_{uuid.uuid4().hex}"
    await _admin(postgres_container, f"CREATE DATABASE {name}")
    yield _pg_url(postgres_container, name, "postgresql+asyncpg")
    await _admin(postgres_container, f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
async def database_url(
    postgres_container: PostgresContainer, template_database: str
) -> AsyncIterator[str]:
    """A migrated database for one test, cloned from the template."""
    name = f"t_{uuid.uuid4().hex}"
    await _admin(postgres_container, f"CREATE DATABASE {name} TEMPLATE {template_database}")
    yield _pg_url(postgres_container, name)
    await _admin(postgres_container, f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
async def redis_url(redis_container: RedisContainer) -> AsyncIterator[str]:
    host = redis_container.get_container_host_ip()
    port = redis_container.get_exposed_port(6379)
    url = f"redis://{host}:{port}/0"
    client = redis_container.get_client()
    client.flushall()
    yield url
    client.flushall()


@pytest.fixture
def fernet_key() -> str:
    return Fernet.generate_key().decode()


@pytest.fixture
def settings_overrides() -> dict[str, object]:
    """Override in a test module to change settings for that module."""
    return {}


@pytest.fixture
def settings(
    database_url: str,
    redis_url: str,
    fernet_key: str,
    settings_overrides: dict[str, object],
    tmp_path: Path,
) -> Settings:
    values: dict[str, object] = {
        "database_url": database_url,
        "redis_url": redis_url,
        "secret_key_encryption": fernet_key,
        "public_base_url": BASE_URL,
        "migrate_on_start": False,
        "alerts_poll_seconds": 0,
        "log_level": "WARNING",
        "upload_dir": tmp_path / "uploads",
    }
    values.update(settings_overrides)
    return Settings(**values)  # type: ignore[arg-type]


@pytest.fixture
def broker() -> Iterator[StubBroker]:
    """A broker that keeps messages in memory; nothing reaches Redis."""
    stub = StubBroker()
    stub.emit_after("process_boot")
    yield stub
    stub.close()


@pytest.fixture
async def app(settings: Settings, broker: StubBroker) -> AsyncIterator[object]:
    application = create_app(settings, broker=broker)
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: object) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)  # type: ignore[arg-type]
    async with AsyncClient(transport=transport, base_url=BASE_URL) as http:
        yield http


@pytest.fixture
async def session(app: object) -> AsyncIterator[AsyncSession]:
    factory = app.state.services.sessionmaker  # type: ignore[attr-defined]
    async with factory() as db:
        yield db


@pytest.fixture
async def db(database_url: str) -> AsyncIterator[AsyncSession]:
    """A session on a fresh migrated database, without the application."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine(database_url.replace("postgresql://", "postgresql+asyncpg://", 1))
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()
