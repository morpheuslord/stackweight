"""Release 1.0.2 on a filled database of 1.0.1: every scan becomes a version of ``main``."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from stackweight_server.db import migrate

BEFORE = "0008"
ORG = "00000000-0000-0000-0000-000000000001"
SHOP, EMPTY = (f"00000000-0000-0000-0000-00000000001{n}" for n in (1, 2))
SCANS = [f"00000000-0000-0000-0000-0000000000a{n}" for n in range(1, 6)]
AT = datetime(2026, 12, 1, tzinfo=UTC)


@asynccontextmanager
async def _connected(url: str) -> AsyncIterator[AsyncConnection]:
    engine = create_async_engine(url, poolclass=pool.NullPool)
    try:
        async with engine.begin() as conn:
            yield conn
    finally:
        await engine.dispose()


async def _fill(conn: AsyncConnection) -> None:
    """Two projects; one has a line of five scans of which the third failed."""

    async def run(sql: str, **values: Any) -> None:
        await conn.execute(text(sql), values)

    await run(
        "INSERT INTO organisations (id, name, slug, settings) VALUES (:id, 'A', 'a', '{}')", id=ORG
    )
    for project, slug, count in ((SHOP, "shop", 5), (EMPTY, "empty", 0)):
        await run(
            "INSERT INTO projects (id, org_id, name, slug, settings, scan_count) "
            "VALUES (:id, :org, 'P', :slug, '{}', :count)",
            id=project, org=ORG, slug=slug, count=count,
        )  # fmt: skip
    for i, scan in enumerate(SCANS):
        failed = i == 2
        await run(
            "INSERT INTO scans (id, project_id, source, status, stats, number, name, "
            "parent_scan_id, created_at) VALUES (:id, :project, :source, :status, '{}', :number, "
            ":name, :edited, :at)",
            id=scan,
            project=SHOP,
            source="upload" if i % 2 == 0 else "agent",
            status="failed" if failed else "done",
            number=i + 1,
            name="Bigger database" if i == 3 else None,
            edited=SCANS[0] if i == 3 else None,
            at=AT + timedelta(days=i),
        )
        if failed:
            continue
        kind = "mixed" if i == 4 else "terraform"
        document = {"stack_kind": kind, "resources": [], "frameworks": []}
        await run(
            "INSERT INTO parsed_stacks (id, scan_id, document, size_bytes) "
            "VALUES (gen_random_uuid(), :scan, cast(:document AS jsonb), 10)",
            scan=scan, document=json.dumps(document),
        )  # fmt: skip
        scenario = f"00000000-0000-0000-0000-0000000000b{i}"
        await run(
            "INSERT INTO scenarios (id, scan_id, name, is_baseline, overrides, toggles, "
            "added_resources, unknown_fills, load_inputs, pricing_adjustments, version) "
            "VALUES (:id, :scan, 'Baseline', true, '{}', '{}', '[]', '{}', '{}', '{}', 1)",
            id=scenario, scan=scan,
        )  # fmt: skip
        for n, total in enumerate(("1.5", f"{i + 10}.25")):
            await run(
                "INSERT INTO evaluations (id, scenario_id, input_hash, estimate, load, "
                "computed_at, duration_ms) VALUES (gen_random_uuid(), :scenario, :hash, "
                "cast(:estimate AS jsonb), '{}', :at, 1)",
                scenario=scenario,
                hash=f"{i}{n}".ljust(64, "0"),
                estimate=json.dumps({"totals": {"total_usd": total}}),
                at=AT + timedelta(days=i, hours=n),
            )


async def test_0010_makes_one_line_of_the_scans(empty_database_url: str) -> None:
    url = empty_database_url
    await migrate.upgrade_async(url, BEFORE)
    async with _connected(url) as conn:
        await _fill(conn)
    await migrate.upgrade_async(url)
    async with _connected(url) as conn:
        found = await conn.execute(
            text(
                "SELECT b.name, b.state, b.protected, b.head_scan_id::text, b.project_id::text "
                "FROM branches b ORDER BY b.project_id"
            )
        )
        assert [tuple(r) for r in found] == [
            ("main", "open", True, SCANS[4], SHOP),
            ("main", "open", True, None, EMPTY),
        ]
        links = await conn.execute(
            text("SELECT scan_id::text, position, parent_id::text FROM scan_parents ORDER BY 1")
        )
        # The one that failed is passed over; an edited one follows the scan before it.
        assert [tuple(r) for r in links] == [
            (SCANS[1], 0, SCANS[0]),
            (SCANS[3], 0, SCANS[1]),
            (SCANS[4], 0, SCANS[3]),
        ]
        rows = await conn.execute(
            text(
                "SELECT number, length(content_id), message, parent_scan_id::text, "
                "total_usd::text, branch_id IS NOT NULL, "
                "jsonb_path_query_array(system, '$.deployments[*].name')::text "
                "FROM scans ORDER BY number"
            )
        )
        assert [tuple(r) for r in rows] == [
            (1, 64, None, None, "10.25", True, '["base"]'),
            (2, 64, None, None, "11.25", True, '["base"]'),
            (3, None, None, None, None, True, "[]"),
            (4, 64, "Bigger database", SCANS[0], "13.25", True, '["base"]'),
            (5, 64, None, None, "14.25", True, '["base", "ansible"]'),
        ]
        ids = await conn.execute(text("SELECT count(DISTINCT content_id) FROM scans"))
        assert ids.scalar_one() == 4


async def test_0010_goes_back_with_what_was_made_since(empty_database_url: str) -> None:
    url = empty_database_url
    await migrate.upgrade_async(url, BEFORE)
    async with _connected(url) as conn:
        await _fill(conn)
    await migrate.upgrade_async(url)
    async with _connected(url) as conn:
        await conn.execute(text("UPDATE scans SET source = 'merge' WHERE number = 5"))
        await conn.execute(text("UPDATE scans SET source = 'restore' WHERE number = 4"))
        user = "00000000-0000-0000-0000-0000000000c1"
        await conn.execute(
            text(
                "INSERT INTO users (id, email, is_superadmin, totp_enabled) "
                "VALUES (:id, 'a@example.com', false, false)"
            ),
            {"id": user},
        )
        await conn.execute(
            text(
                "INSERT INTO agent_keys (id, user_id, name, prefix, key_hash, expires_at, scopes) "
                "VALUES (gen_random_uuid(), :user, 'laptop', 'swk_y', 'h', now(), '[]')"
            ),
            {"user": user},
        )
    await asyncio.to_thread(migrate.downgrade, url, BEFORE)
    async with _connected(url) as conn:
        kept = await conn.execute(text("SELECT number, source FROM scans ORDER BY number"))
        assert [tuple(r) for r in kept] == [
            (1, "upload"),
            (2, "agent"),
            (3, "upload"),
            (4, "agent"),
            (5, "agent"),
        ]
        # A key that belongs to a person means nothing to the older release.
        assert (await conn.execute(text("SELECT count(*) FROM agent_keys"))).scalar_one() == 0
        assert (await conn.execute(text("SELECT count(*) FROM evaluations"))).scalar_one() == 8
    await migrate.upgrade_async(url)
