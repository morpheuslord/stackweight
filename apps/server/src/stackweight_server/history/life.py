"""The life of one resource: what each scan of a branch did to it.

It is read from the comparisons that are stored already, one entry of each, so no stack or
estimate document leaves the database.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight.history.model import ResourceChange
from stackweight_server.history.extras import scan_extras
from stackweight_server.history.views import ResourceVersionOut
from stackweight_server.repositories.history import HistoryRepository

_ENTRIES = text(
    """
    SELECT scans.id AS scan_id, entry.value AS entry, steps.titles AS titles
    FROM scans
    JOIN scan_changes ON scan_changes.key = scans.comparison ->> 'key'
    CROSS JOIN LATERAL jsonb_array_elements(scan_changes.result -> 'resources') AS entry
    LEFT JOIN LATERAL (
        SELECT jsonb_agg(step.value ->> 'title') AS titles
        FROM jsonb_array_elements(scan_changes.result -> 'steps') AS step
        WHERE entry.value -> 'steps' ? (step.value ->> 'id')
    ) AS steps ON true
    WHERE scans.id = ANY(:ids)
      AND (
          entry.value ->> 'address' = ANY(:names)
          OR entry.value ->> 'before_address' = ANY(:names)
      )
    """
).bindparams(bindparam("ids", type_=ARRAY(UUID(as_uuid=True))), bindparam("names"))

_COSTS = text(
    """
    SELECT scans.id,
        EXISTS (
            SELECT 1 FROM jsonb_array_elements(parsed_stacks.document -> 'resources') AS r
            WHERE r.value ->> 'address' = ANY(:names)
        ) AS there,
        (
            SELECT sum((item.value ->> 'monthly_usd')::numeric)
            FROM jsonb_array_elements(evaluations.estimate -> 'line_items') AS item
            WHERE item.value ->> 'address' = ANY(:names)
        ) AS usd,
        EXISTS (
            SELECT 1 FROM jsonb_each_text(evaluations.estimate -> 'resource_states') AS state
            WHERE state.key = ANY(:names) AND state.value = 'free'
        ) AS free
    FROM scans
    JOIN parsed_stacks ON parsed_stacks.scan_id = scans.id
    LEFT JOIN evaluations ON evaluations.id = scans.recorded_evaluation_id
    WHERE scans.id = ANY(:ids)
    """
).bindparams(bindparam("ids", type_=ARRAY(UUID(as_uuid=True))), bindparam("names"))


async def _entries(
    db: AsyncSession, line: Sequence[uuid.UUID], names: set[str]
) -> dict[uuid.UUID, tuple[ResourceChange, list[str]]]:
    """Return the entries of the resource in the stored comparisons.

    A resource that moved to another file or framework had another address before, so the
    search goes on until no new name turns up.
    """
    while True:
        rows = await db.execute(_ENTRIES, {"ids": list(line), "names": sorted(names)})
        out: dict[uuid.UUID, tuple[ResourceChange, list[str]]] = {}
        found: set[str] = set()
        for scan_id, entry, titles in rows.all():
            change = ResourceChange.model_validate(entry)
            out[scan_id] = change, [str(t) for t in titles or []]
            found |= {n for n in (change.address, change.before_address) if n}
        if found <= names:
            return out
        names |= found


def _title(status: str, titles: Sequence[str]) -> str:
    if titles:
        return titles[0]
    return {"added": "Added", "removed": "Removed", "same": "Not changed"}.get(status, "Changed")


async def resource_life(
    db: AsyncSession, line: Sequence[uuid.UUID], address: str
) -> list[ResourceVersionOut]:
    """Return the versions of one resource along ``line``, given newest first, oldest first.

    Args:
        db: The database session.
        line: The scans to read, the newest first.
        address: The address in any of them.
    """
    names = {address}
    entries = await _entries(db, line, names)
    costs: dict[uuid.UUID, tuple[bool, Decimal | None]] = {}
    for scan_id, there, usd, free in (
        await db.execute(_COSTS, {"ids": list(line), "names": sorted(names)})
    ).all():
        costs[scan_id] = bool(there), Decimal(0) if usd is None and free else usd
    if not any(there for there, _ in costs.values()):
        return []
    scans = await HistoryRepository(db).scans(line)
    extras = await scan_extras(db, list(scans.values()))
    out: list[ResourceVersionOut] = []
    seen = False
    for scan_id in reversed(line):
        scan = scans.get(scan_id)
        there, usd = costs.get(scan_id, (False, None))
        if scan is None or (not there and not seen):
            continue
        change, titles = entries.get(scan_id, (None, []))
        status: Any = change.status if change is not None else "same"
        if not seen:
            status = "added"
        elif not there:
            status = "removed"
        extra = extras[scan_id]
        out.append(
            ResourceVersionOut(
                version=str(scan.number),
                at=scan.created_at,
                usd=usd if there else None,
                status=status,
                title="First seen" if not seen and not titles else _title(status, titles),
                attributes=change.attributes if change is not None else [],
                scan_id=scan.id,
                number=scan.number,
                branch=extra.branch,
                author=extra.author,
            )
        )
        seen = there
    return out
