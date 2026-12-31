import asyncio
from datetime import UTC, datetime

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, pool, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from stackweight_server.db import migrate
from stackweight_server.db.base import Base

EXPECTED_TABLES = {
    "ai_settings",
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
    "branches",
    "scan_parents",
    "scan_tags",
    "history_events",
    "scan_changes",
    "deployment_settings",
    "device_sign_ins",
    "alert_rules",
    "alert_channels",
    "alerts",
    "alert_deliveries",
    "cloud_scans",
    "cloud_readings",
    "cloud_sign_ins",
    "cloud_identity_keys",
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
            found = await conn.execute(
                text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'prices'")
            )
            indexes = {str(name): str(definition) for name, definition in found.all()}
    finally:
        await engine.dispose()
    assert diff == []
    assert "ix_prices_attributes" not in indexes
    assert "(attributes ->> 'instanceType'::text)" in indexes["ix_prices_instance_type"]
    assert "(attributes ->> 'productFamily'::text)" in indexes["ix_prices_product_family"]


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


async def test_0005_numbers_existing_scans_by_age(empty_database_url: str) -> None:
    await migrate.upgrade_async(empty_database_url, "0004")
    engine = create_async_engine(empty_database_url, poolclass=pool.NullPool)
    org = "00000000-0000-0000-0000-000000000001"
    projects = ("00000000-0000-0000-0000-000000000002", "00000000-0000-0000-0000-000000000003")
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO organisations (id, name, slug, settings) "
                    "VALUES (:id, 'A', 'a', '{}')"
                ),
                {"id": org},
            )
            for i, project in enumerate(projects):
                await conn.execute(
                    text(
                        "INSERT INTO projects (id, org_id, name, slug, settings) "
                        "VALUES (:id, :org, 'P', :slug, '{}')"
                    ),
                    {"id": project, "org": org, "slug": f"p{i}"},
                )
            for scan, project, created in (
                (
                    "00000000-0000-0000-0000-00000000000a",
                    projects[0],
                    datetime(2026, 1, 2, tzinfo=UTC),
                ),
                (
                    "00000000-0000-0000-0000-00000000000b",
                    projects[0],
                    datetime(2026, 1, 1, tzinfo=UTC),
                ),
                (
                    "00000000-0000-0000-0000-00000000000c",
                    projects[1],
                    datetime(2026, 1, 3, tzinfo=UTC),
                ),
            ):
                await conn.execute(
                    text(
                        "INSERT INTO scans (id, project_id, source, status, stats, created_at) "
                        "VALUES (:id, :project, 'upload', 'done', '{}', :created)"
                    ),
                    {"id": scan, "project": project, "created": created},
                )
        await migrate.upgrade_async(empty_database_url)
        async with engine.connect() as conn:
            rows = await conn.execute(text("SELECT id::text, number FROM scans"))
            numbers = {row[0]: row[1] for row in rows}
            rows = await conn.execute(text("SELECT id::text, scan_count FROM projects"))
            counts = {row[0]: row[1] for row in rows}
    finally:
        await engine.dispose()
    assert numbers == {
        "00000000-0000-0000-0000-00000000000a": 2,
        "00000000-0000-0000-0000-00000000000b": 1,
        "00000000-0000-0000-0000-00000000000c": 1,
    }
    assert counts == {projects[0]: 2, projects[1]: 1}


async def test_0009_copies_figures_out_of_stored_evaluations(empty_database_url: str) -> None:
    """Rows stored before get them, and a document replaced later changes them with it."""
    await migrate.upgrade_async(empty_database_url, "0008")
    engine = create_async_engine(empty_database_url, poolclass=pool.NullPool)
    names = ("org", "project", "scan", "scenario", "evaluation")
    ids = {name: f"00000000-0000-0000-0000-00000000000{n}" for n, name in enumerate(names)}
    figures = text("SELECT totals, range_usd, coverage, top_bottleneck FROM evaluations")
    try:
        async with engine.begin() as conn:
            for statement in (
                "INSERT INTO organisations (id, name, slug, settings) "
                "VALUES (:org, 'A', 'a', '{}')",
                "INSERT INTO projects (id, org_id, name, slug, settings) "
                "VALUES (:project, :org, 'P', 'p', '{}')",
                "INSERT INTO scans (id, project_id, source, status, stats, number) "
                "VALUES (:scan, :project, 'upload', 'done', '{}', 1)",
                "INSERT INTO scenarios (id, scan_id, name, is_baseline, overrides, toggles, "
                "added_resources, unknown_fills, load_inputs, pricing_adjustments) "
                "VALUES (:scenario, :scan, 'B', true, '{}', '{}', '[]', '{}', "
                "'{}', '{}')",
                "INSERT INTO evaluations (id, scenario_id, input_hash, estimate, load, "
                "computed_at, duration_ms) VALUES (:evaluation, :scenario, 'h', "
                """'{"totals": {"total_usd": "12.50"}, "range_usd": ["10", "15"], """
                """"coverage": {"score": 0.5}, "line_items": []}', """
                """'{"result": {"bottlenecks": [{"address": "a.b"}, {"address": "c.d"}]}}', """
                "now(), 1)",
            ):
                wanted = text(statement)
                await conn.execute(wanted, {k: ids[k] for k in wanted.compile().params})
        await migrate.upgrade_async(empty_database_url, "0009")
        async with engine.begin() as conn:
            before = tuple((await conn.execute(figures)).one())
            await conn.exec_driver_sql(
                """UPDATE evaluations SET estimate = '{"totals": {"total_usd": "9"}}', """
                """load = '{"result": null}'"""
            )
            after = tuple((await conn.execute(figures)).one())
    finally:
        await engine.dispose()
    assert before == ({"total_usd": "12.50"}, ["10", "15"], {"score": 0.5}, {"address": "a.b"})
    assert after == ({"total_usd": "9"}, None, None, None)


async def test_0017_goes_back_to_one_reading_for_each_project(empty_database_url: str) -> None:
    """The general one stays, or the newest one of a project that has none."""
    await migrate.upgrade_async(empty_database_url, "0016")
    engine = create_async_engine(empty_database_url, poolclass=pool.NullPool)
    org, first, second = (f"00000000-0000-0000-0000-00000000000{n}" for n in range(3))
    reading = text(
        "INSERT INTO cloud_readings (id, project_id, environment, read_at, document) "
        "VALUES (gen_random_uuid(), :project, :environment, :read_at, '')"
    )
    scan = text(
        "INSERT INTO cloud_scans (id, project_id, environment, status, scheduled, scope, "
        "accounts, attempt) VALUES (gen_random_uuid(), :project, :environment, 'waiting', false, "
        "'{}', '[]', 0)"
    )
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO organisations (id, name, slug, settings) "
                    "VALUES (:id, 'A', 'a', '{}')"
                ),
                {"id": org},
            )
            for project in (first, second):
                await conn.execute(
                    text(
                        "INSERT INTO projects (id, org_id, name, slug, settings) "
                        "VALUES (:id, :org, 'P', :slug, '{}')"
                    ),
                    {"id": project, "org": org, "slug": project[-1]},
                )
            await conn.execute(
                text(
                    "INSERT INTO cloud_readings (id, project_id, read_at, document) "
                    "VALUES (gen_random_uuid(), :project, :read_at, '')"
                ),
                {"project": first, "read_at": datetime(2026, 1, 1, tzinfo=UTC)},
            )
        await migrate.upgrade_async(empty_database_url, "0017")
        async with engine.begin() as conn:
            for project, environment, day in (
                (first, "prod", 5),
                (second, "prod", 3),
                (second, "staging", 4),
            ):
                values = {"project": project, "environment": environment}
                read_at = datetime(2026, 1, day, tzinfo=UTC)
                await conn.execute(reading, {**values, "read_at": read_at})
                await conn.execute(scan, values)
            await conn.execute(scan, {"project": second, "environment": ""})
        await asyncio.to_thread(migrate.downgrade, empty_database_url, "0016")
        async with engine.connect() as conn:
            rows = await conn.execute(text("SELECT project_id::text, read_at FROM cloud_readings"))
            kept = {row[0]: row[1].day for row in rows}
            rows = await conn.execute(
                text("SELECT project_id::text FROM cloud_scans WHERE status = 'waiting'")
            )
            waiting = [row[0] for row in rows]
        await migrate.upgrade_async(empty_database_url)
    finally:
        await engine.dispose()
    assert kept == {first: 1, second: 4}
    assert waiting == [second]


async def test_0018_goes_back_without_the_keys_for_every_project(empty_database_url: str) -> None:
    """Such a key has no place in the older table, and the keys of projects stay."""
    await migrate.upgrade_async(empty_database_url)
    engine = create_async_engine(empty_database_url, poolclass=pool.NullPool)
    key = (
        "INSERT INTO agent_keys (id, name, prefix, key_hash, expires_at, scopes) "
        "VALUES (gen_random_uuid(), 'k', '{0}', '{0}', now(), '[\"{1}\"]')"
    )
    try:
        async with engine.begin() as conn:
            await conn.execute(text(key.format("one", "security.scan")))
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(text(key.format("two", "scan.submit")))
        await asyncio.to_thread(migrate.downgrade, empty_database_url, "0017")
        async with engine.connect() as conn:
            kept = (await conn.execute(text("SELECT count(*) FROM agent_keys"))).scalar_one()
        await migrate.upgrade_async(empty_database_url)
    finally:
        await engine.dispose()
    assert kept == 0
