"""The life of one resource: what each scan of a branch did to it, and what moved it between two.

It is read from the comparisons that are stored already, one entry of each, so no stack or
estimate document leaves the database.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight.history.model import ResourceChange
from stackweight.history.words import labels_of
from stackweight.models.resource import Resource
from stackweight_server.db.models import Branch
from stackweight_server.history.extras import authors, scan_extras
from stackweight_server.history.views import ResourceVersionOut
from stackweight_server.repositories.history import HistoryRepository

_ENTRIES = text(
    """
    SELECT scans.id AS scan_id, entry.value AS entry, steps.titles AS titles
    FROM scans
    JOIN scan_changes ON scan_changes.key = scans.comparison ->> 'key'
    CROSS JOIN LATERAL jsonb_array_elements(scan_changes.result -> 'resources') AS entry
    LEFT JOIN LATERAL (
        SELECT jsonb_agg(
            step.value ->> 'title'
            ORDER BY step.value ->> 'kind' IN ('load', 'price', 'priced'), step.ordinality
        ) AS titles
        FROM jsonb_array_elements(scan_changes.result -> 'steps')
            WITH ORDINALITY AS step (value, ordinality)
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

_EVENTS: Final = text(
    """
    SELECT events.id, events.at, events.kind, events.title, events.scan_id, events.by_user_id,
        (
            SELECT sum((item.value ->> 'monthly_usd')::numeric)
            FROM jsonb_array_elements(evaluations.estimate -> 'line_items') AS item
            WHERE item.value ->> 'address' = ANY(:names)
        ) AS usd
    FROM history_events AS events
    JOIN evaluations ON evaluations.id = events.evaluation_id
    WHERE events.scan_id = ANY(:ids) AND events.branch_id = :branch
    ORDER BY events.at, events.id
    """
).bindparams(
    bindparam("ids", type_=ARRAY(UUID(as_uuid=True))),
    bindparam("names"),
    bindparam("branch", type_=UUID(as_uuid=True)),
)

_RESOURCE: Final = text(
    """
    SELECT entry.value
    FROM parsed_stacks
    CROSS JOIN LATERAL jsonb_array_elements(parsed_stacks.document -> 'resources') AS entry
    WHERE parsed_stacks.scan_id = :id AND entry.value ->> 'address' = ANY(:names)
    LIMIT 1
    """
).bindparams(bindparam("id", type_=UUID(as_uuid=True)), bindparam("names"))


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
    return {"removed": "Removed", "same": "Not changed"}.get(status, "Changed")


async def _events(
    db: AsyncSession, line: Sequence[uuid.UUID], names: set[str], branch: Branch
) -> dict[uuid.UUID, list[ResourceVersionOut]]:
    """Return what moved the price between two scans, by the scan it happened on.

    An event whose evaluation is not kept any more is left out: what it did to this one
    resource is not known.
    """
    rows = (
        await db.execute(_EVENTS, {"ids": list(line), "names": sorted(names), "branch": branch.id})
    ).all()
    who = await authors(db, ((r.by_user_id, None) for r in rows))
    out: dict[uuid.UUID, list[ResourceVersionOut]] = {}
    for row in rows:
        event = ResourceVersionOut(
            version=str(row.id),
            at=row.at,
            usd=row.usd,
            status="follows",
            title=row.title,
            kind=row.kind,
            scan_id=row.scan_id,
            number=None,
            branch=branch.name,
            author=who.get((row.by_user_id, None)),
        )
        out.setdefault(row.scan_id, []).append(event)
    return out


async def _label(db: AsyncSession, scan_id: uuid.UUID, names: set[str], address: str) -> str:
    found = await db.scalar(_RESOURCE, {"id": scan_id, "names": sorted(names)})
    if found is None:  # pragma: no cover - the scan was picked because it has the resource
        return address
    resource = Resource.model_validate(found)
    return labels_of([resource])[resource.address]


async def resource_life(
    db: AsyncSession, line: Sequence[uuid.UUID], address: str, branch: Branch
) -> list[ResourceVersionOut]:
    """Return the versions of one resource along ``line``, given newest first, oldest first.

    Price pulls, load versions and updates that moved its price are listed between the scans.

    Args:
        db: The database session.
        line: The scans to read, the newest first.
        address: The address in any of them.
        branch: The branch the line belongs to.
    """
    names = {address}
    entries = await _entries(db, line, names)
    costs: dict[uuid.UUID, tuple[bool, Decimal | None]] = {}
    for scan_id, there, usd, free in (
        await db.execute(_COSTS, {"ids": list(line), "names": sorted(names)})
    ).all():
        costs[scan_id] = bool(there), Decimal(0) if usd is None and free else usd
    having = [i for i in line if costs.get(i, (False, None))[0]]
    if not having:
        return []
    label = await _label(db, having[0], names, address)
    scans = await HistoryRepository(db).scans(line)
    extras = await scan_extras(db, list(scans.values()))
    events = await _events(db, line, names, branch)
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
        elif status == "follows" and out[-1].usd == usd:
            status, titles = "same", []  # the event before it says what happened
        extra = extras[scan_id]
        out.append(
            ResourceVersionOut(
                version=str(scan.number),
                at=scan.created_at,
                usd=usd if there else None,
                status=status,
                title=f"{label} added" if not seen else _title(status, titles),
                attributes=change.attributes if change is not None else [],
                scan_id=scan.id,
                number=scan.number,
                branch=extra.branch,
                author=extra.author,
            )
        )
        seen = there
        out.extend(_that_moved_it(out[-1], events.get(scan_id, ())) if there else ())
    return out


def _that_moved_it(
    since: ResourceVersionOut, events: Sequence[ResourceVersionOut]
) -> list[ResourceVersionOut]:
    out = []
    usd = since.usd
    for event in events:
        if event.usd != usd:
            out.append(event)
            usd = event.usd
    return out
