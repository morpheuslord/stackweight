import asyncio

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, pool, text
from sqlalchemy.ext.asyncio import create_async_engine

from stackweight_server.db import migrate
from stackweight_server.db.base import Base

EXPECTED_TABLES = {
    "users",
    "identities",
    "recovery_codes",
    "password_reset_tokens",
    "organisations",
    "org_members",
    "teams",
    "team_members",
    "invites",
    "projects",
    "project_grants",
    "agent_keys",
    "scans",
    "parsed_stacks",
    "scenarios",
    "evaluations",
    "definition_sets",
    "definition_set_versions",
    "benchmark_entries",
    "price_snapshots",
    "prices",
    "audit_events",
}


async def _tables(url: str) -> set[str]:
    engine = create_async_engine(url, poolclass=pool.NullPool)
    try:
        async with engine.connect() as conn:
            names = await conn.run_sync(lambda c: set(inspect(c).get_table_names()))
    finally:
        await engine.dispose()
    return names - {"alembic_version"}


async def test_upgrade_downgrade_round_trip(empty_database_url: str) -> None:
    await migrate.upgrade_async(empty_database_url)
    assert await _tables(empty_database_url) == EXPECTED_TABLES
    await asyncio.to_thread(migrate.downgrade, empty_database_url, "base")
    assert await _tables(empty_database_url) == set()
    await migrate.upgrade_async(empty_database_url)
    assert await _tables(empty_database_url) == EXPECTED_TABLES


async def test_models_match_migration(database_url: str) -> None:
    url = database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(url, poolclass=pool.NullPool)
    try:
        async with engine.connect() as conn:
            diff = await conn.run_sync(
                lambda c: compare_metadata(
                    MigrationContext.configure(
                        c, opts={"compare_type": True, "compare_server_default": True}
                    ),
                    Base.metadata,
                )
            )
            gin = await conn.execute(
                text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_prices_attributes'")
            )
            assert "USING gin" in gin.scalar_one()
    finally:
        await engine.dispose()
    assert diff == []


async def test_0003_keeps_existing_keys_sending_scans(empty_database_url: str) -> None:
    await migrate.upgrade_async(empty_database_url, "0002")
    engine = create_async_engine(empty_database_url, poolclass=pool.NullPool)
    try:
        async with engine.begin() as conn:
            for statement in (
                "INSERT INTO organisations (id, name, slug, settings) "
                "VALUES ('00000000-0000-0000-0000-000000000001', 'A', 'a', '{}')",
                "INSERT INTO projects (id, org_id, name, slug, settings) VALUES "
                "('00000000-0000-0000-0000-000000000002', "
                "'00000000-0000-0000-0000-000000000001', 'P', 'p', '{}')",
                "INSERT INTO agent_keys (id, project_id, name, prefix, key_hash, expires_at) "
                "VALUES ('00000000-0000-0000-0000-000000000003', "
                "'00000000-0000-0000-0000-000000000002', 'ci', 'swk_x', 'h', now())",
            ):
                await conn.execute(text(statement))
        await migrate.upgrade_async(empty_database_url)
        async with engine.connect() as conn:
            scopes = (await conn.execute(text("SELECT scopes FROM agent_keys"))).scalar_one()
            creator = (await conn.execute(text("SELECT created_by FROM projects"))).scalar_one()
    finally:
        await engine.dispose()
    assert scopes == ["scan.submit"]
    assert creator is None
