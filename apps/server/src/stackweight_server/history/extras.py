"""What a scan row does not say by itself: its branch, parents, tags and author.

Read for many scans at once with a fixed number of queries, so a list of scans does not cost
a query per scan.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight.models.parsed_stack import Deployment, Environment
from stackweight_server.db.models import (
    AgentKey,
    Branch,
    EvaluationRecord,
    Scan,
    ScanParent,
    ScanTag,
    User,
)
from stackweight_server.db.models.history import LIVE_TAG
from stackweight_server.history.views import AuthorOut, ScanCounts
from stackweight_server.repositories.summaries import without_price


@dataclass(slots=True)
class ScanExtras:
    """What other tables say about one scan.

    Attributes:
        branch: The name of its branch.
        parents: Its parents, in order.
        tags: Its tags without the live mark, sorted.
        live: Whether it has the live mark.
        author: Who made it.
        unpriced: Its resources that have no price in the total the history keeps.
    """

    branch: str | None = None
    parents: list[uuid.UUID] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    live: bool = False
    author: AuthorOut | None = None
    unpriced: int = 0

    @staticmethod
    def deployments(scan: Scan) -> list[Deployment]:
        """Return the deployments kept with the scan; none when they no longer validate."""
        raw = (scan.system or {}).get("deployments")
        if not isinstance(raw, list):
            return []
        try:
            return [Deployment.model_validate(d) for d in raw]
        except ValidationError:
            return []

    @staticmethod
    def environments(scan: Scan) -> list[Environment]:
        """Return the environments the scan's code has values for."""
        raw = (scan.system or {}).get("environments")
        try:
            return [Environment.model_validate(e) for e in raw] if isinstance(raw, list) else []
        except ValidationError:
            return []

    @staticmethod
    def counts(scan: Scan) -> ScanCounts:
        """Return the scan's counts, with those of the comparison once it is worked out."""
        found = scan.comparison or {}
        return ScanCounts(
            added=found.get("added"),
            changed=found.get("changed"),
            removed=found.get("removed"),
            resources=int((scan.stats or {}).get("resources", 0)),
        )


def person(user: User) -> str:
    """Return the name shown for a user: their display name, or the start of their address."""
    return user.display_name or user.email.partition("@")[0]


async def authors(
    db: AsyncSession, made_by: Iterable[tuple[uuid.UUID | None, uuid.UUID | None]]
) -> dict[tuple[uuid.UUID | None, uuid.UUID | None], AuthorOut]:
    """Return who each ``(user id, agent key id)`` pair is.

    Something made with a personal key was made by its person; a project key has only a name.
    """
    pairs = {p for p in made_by if p != (None, None)}
    key_ids = {k for _, k in pairs if k is not None}
    keys: dict[uuid.UUID, AgentKey] = {}
    if key_ids:
        rows = await db.execute(select(AgentKey).where(AgentKey.id.in_(key_ids)))
        keys = {k.id: k for k in rows.scalars()}
    user_ids = {u for u, _ in pairs if u is not None}
    user_ids |= {k.user_id for k in keys.values() if k.user_id is not None}
    names: dict[uuid.UUID, str] = {}
    if user_ids:
        users = await db.execute(select(User).where(User.id.in_(user_ids)))
        names = {u.id: person(u) for u in users.scalars()}
    out: dict[tuple[uuid.UUID | None, uuid.UUID | None], AuthorOut] = {}
    for user_id, key_id in pairs:
        key = keys.get(key_id) if key_id is not None else None
        who = user_id or (key.user_id if key is not None else None)
        if who is not None and who in names:
            out[(user_id, key_id)] = AuthorOut(name=names[who], kind="user")
        elif key is not None:
            out[(user_id, key_id)] = AuthorOut(name=key.name, kind="agent")
    return out


async def scan_extras(db: AsyncSession, scans: Sequence[Scan]) -> dict[uuid.UUID, ScanExtras]:
    """Return what the other tables say about ``scans``, in at most six queries."""
    if not scans:
        return {}
    ids = [s.id for s in scans]
    out = {scan_id: ScanExtras() for scan_id in ids}
    branch_ids = {s.branch_id for s in scans if s.branch_id is not None}
    if branch_ids:
        rows = await db.execute(select(Branch.id, Branch.name).where(Branch.id.in_(branch_ids)))
        names = {i: str(n) for i, n in rows.all()}
        for scan in scans:
            out[scan.id].branch = names.get(scan.branch_id) if scan.branch_id else None
    parents = await db.execute(
        select(ScanParent.scan_id, ScanParent.parent_id)
        .where(ScanParent.scan_id.in_(ids))
        .order_by(ScanParent.scan_id, ScanParent.position)
    )
    for scan_id, parent_id in parents.all():
        out[scan_id].parents.append(parent_id)
    tags = await db.execute(
        select(ScanTag.scan_id, ScanTag.name).where(ScanTag.scan_id.in_(ids)).order_by(ScanTag.name)
    )
    for scan_id, name in tags.all():
        if name == LIVE_TAG:
            out[scan_id].live = True
        else:
            out[scan_id].tags.append(name)
    found = await authors(db, ((s.created_by_user_id, s.created_by_agent_key_id) for s in scans))
    for scan in scans:
        out[scan.id].author = found.get((scan.created_by_user_id, scan.created_by_agent_key_id))
    recorded = {s.recorded_evaluation_id for s in scans if s.recorded_evaluation_id is not None}
    if recorded:
        rows = await db.execute(
            select(EvaluationRecord.id, without_price()).where(EvaluationRecord.id.in_(recorded))
        )
        missing = {i: int(count or 0) for i, count in rows.all()}
        for scan in scans:
            if scan.recorded_evaluation_id is not None:
                out[scan.id].unpriced = missing.get(scan.recorded_evaluation_id, 0)
    return out
