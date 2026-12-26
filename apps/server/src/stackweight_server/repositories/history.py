"""Branches, parent links, tags and events."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable, Sequence
from datetime import datetime

from sqlalchemy import delete, func, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import (
    Branch,
    DefinitionSetVersion,
    DeploymentSettings,
    HistoryEvent,
    Scan,
    ScanParent,
    ScanTag,
)
from stackweight_server.db.models.enums import BranchState
from stackweight_server.db.models.history import LIVE_TAG, MAIN_BRANCH


class HistoryRepository:  # pylint: disable=too-many-public-methods  # one per query
    """Reads and writes what ties a project's scans together."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    # -- branches ------------------------------------------------------------------------------

    async def add_branch(
        self,
        project_id: uuid.UUID,
        name: str,
        *,
        head: uuid.UUID | None = None,
        created_by: uuid.UUID | None = None,
        protected: bool = False,
    ) -> Branch:
        """Create a branch that starts at ``head``."""
        branch = Branch(
            project_id=project_id,
            name=name,
            head_scan_id=head,
            from_scan_id=head,
            state=BranchState.OPEN,
            protected=protected,
            created_by=created_by,
        )
        self.session.add(branch)
        await self.session.flush()
        return branch

    async def branches(self, project_id: uuid.UUID) -> list[Branch]:
        """Return a project's branches: protected first, then open ones, the newest first."""
        found = await self.session.execute(
            select(Branch)
            .where(Branch.project_id == project_id)
            .order_by(
                Branch.protected.desc(),
                (Branch.state == BranchState.OPEN).desc(),
                Branch.id.desc(),
            )
        )
        rows = list(found.scalars())
        rows.sort(key=lambda b: b.name != MAIN_BRANCH)
        return rows

    async def branch(self, project_id: uuid.UUID, name: str) -> Branch | None:
        """Return a branch by name. ``main`` finds the first branch, whatever it is called now."""
        found = await self.session.execute(
            select(Branch).where(Branch.project_id == project_id, Branch.name == name)
        )
        branch = found.scalar_one_or_none()
        return await self.main(project_id) if branch is None and name == MAIN_BRANCH else branch

    async def main(self, project_id: uuid.UUID) -> Branch:
        """Return the project's first branch, whatever it is called now.

        A project always has one: it is made with the project and cannot be deleted.
        """
        found = await self.session.execute(
            select(Branch)
            .where(Branch.project_id == project_id, Branch.protected.is_(True))
            .order_by((Branch.name == MAIN_BRANCH).desc(), Branch.id)
            .limit(1)
        )
        branch = found.scalar_one_or_none()
        return branch or await self.add_branch(project_id, MAIN_BRANCH, protected=True)

    async def newest(self, project_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
        """Return the short id of the newest scan on each project's first branch."""
        found = await self.session.execute(
            select(Branch.project_id, Scan.content_id)
            .join(Scan, Scan.id == Branch.head_scan_id)
            .where(Branch.project_id.in_(project_ids), Branch.protected.is_(True))
        )
        return {project_id: str(content)[:7] for project_id, content in found.all() if content}

    async def lock(self, branch_id: uuid.UUID) -> Branch | None:
        """Return a branch and keep others from moving it until this transaction ends."""
        found = await self.session.execute(
            select(Branch)
            .where(Branch.id == branch_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return found.scalar_one_or_none()

    # -- links ---------------------------------------------------------------------------------

    async def links(self, project_id: uuid.UUID) -> dict[uuid.UUID, list[uuid.UUID]]:
        """Return the parents of every scan of a project that has some, in order."""
        found = await self.session.execute(
            select(ScanParent.scan_id, ScanParent.parent_id)
            .join(Scan, Scan.id == ScanParent.scan_id)
            .where(Scan.project_id == project_id)
            .order_by(ScanParent.scan_id, ScanParent.position)
        )
        out: dict[uuid.UUID, list[uuid.UUID]] = {}
        for scan_id, parent_id in found.all():
            out.setdefault(scan_id, []).append(parent_id)
        return out

    async def parents(self, scan_id: uuid.UUID) -> list[uuid.UUID]:
        """Return one scan's parents, in order."""
        found = await self.session.execute(
            select(ScanParent.parent_id)
            .where(ScanParent.scan_id == scan_id)
            .order_by(ScanParent.position)
        )
        return list(found.scalars())

    async def set_parents(self, scan_id: uuid.UUID, parents: Sequence[uuid.UUID]) -> None:
        """Make ``parents`` the parents of a scan."""
        await self.session.execute(delete(ScanParent).where(ScanParent.scan_id == scan_id))
        self.session.add_all(
            ScanParent(scan_id=scan_id, position=i, parent_id=parent)
            for i, parent in enumerate(dict.fromkeys(parents))
        )
        await self.session.flush()

    async def bridge(self, scan: Scan) -> list[uuid.UUID]:
        """Take a scan out of the line before it is deleted; return what followed it.

        That follows its parents instead, and branches that ended or started at it end or start
        at its first parent.
        """
        parents = await self.parents(scan.id)
        first = parents[0] if parents else None
        children = await self.session.execute(
            select(ScanParent.scan_id).where(ScanParent.parent_id == scan.id)
        )
        found = list(children.scalars())
        for child in found:
            kept: list[uuid.UUID] = []
            for parent in await self.parents(child):
                kept.extend(parents if parent == scan.id else [parent])
            await self.set_parents(child, kept[:2])
            await self.session.execute(update(Scan).where(Scan.id == child).values(comparison=None))
        for column in (Branch.head_scan_id, Branch.from_scan_id):
            await self.session.execute(
                update(Branch).where(column == scan.id).values({column: first})
            )
        return found

    # -- tags ----------------------------------------------------------------------------------

    async def tag(self, project_id: uuid.UUID, name: str) -> ScanTag | None:
        """Return a tag by name."""
        found = await self.session.execute(
            select(ScanTag).where(ScanTag.project_id == project_id, ScanTag.name == name)
        )
        return found.scalar_one_or_none()

    async def tags(self, project_id: uuid.UUID) -> list[tuple[ScanTag, int]]:
        """Return a project's tags with their scans' numbers, ``live`` first."""
        found = await self.session.execute(
            select(ScanTag, Scan.number)
            .join(Scan, Scan.id == ScanTag.scan_id)
            .where(ScanTag.project_id == project_id)
            .order_by((ScanTag.name == LIVE_TAG).desc(), ScanTag.name)
        )
        return [(tag, int(number)) for tag, number in found.all()]

    # -- what is looked at every day -------------------------------------------------------------

    async def watched(self, project_id: uuid.UUID) -> dict[uuid.UUID, Branch | None]:
        """Return the newest scan of each open branch and the live scan, with their branch.

        These are the scans whose total is kept up to date and whose movements are recorded.
        The branch is ``None`` for a live scan that is no branch's newest.
        """
        out: dict[uuid.UUID, Branch | None] = {}
        for branch in await self.branches(project_id):
            if branch.state is BranchState.OPEN and branch.head_scan_id is not None:
                out.setdefault(branch.head_scan_id, branch)
        live = await self.tag(project_id, LIVE_TAG)
        if live is not None:
            out.setdefault(live.scan_id, None)
        return out

    # -- pages ---------------------------------------------------------------------------------

    async def scans_before(
        self,
        project_id: uuid.UUID,
        before: tuple[datetime, uuid.UUID] | None,
        limit: int,
        only: Collection[uuid.UUID] | None = None,
    ) -> list[Scan]:
        """Return scans older than ``before``, the newest first."""
        query = select(Scan).where(Scan.project_id == project_id)
        if before is not None:
            query = query.where(tuple_(Scan.created_at, Scan.id) < before)
        if only is not None:
            query = query.where(Scan.id.in_(only))
        query = query.order_by(Scan.created_at.desc(), Scan.id.desc()).limit(limit)
        return list((await self.session.execute(query)).scalars())

    async def events_before(
        self,
        project_id: uuid.UUID,
        before: tuple[datetime, uuid.UUID] | None,
        limit: int,
        branch_id: uuid.UUID,
    ) -> list[HistoryEvent]:
        """Return the events of one branch older than ``before``, the newest first."""
        query = select(HistoryEvent).where(
            HistoryEvent.project_id == project_id, HistoryEvent.branch_id == branch_id
        )
        if before is not None:
            query = query.where(tuple_(HistoryEvent.at, HistoryEvent.id) < before)
        query = query.order_by(HistoryEvent.at.desc(), HistoryEvent.id.desc()).limit(limit)
        return list((await self.session.execute(query)).scalars())

    async def events_on(
        self, scan_ids: Collection[uuid.UUID], branch_id: uuid.UUID
    ) -> dict[uuid.UUID, list[HistoryEvent]]:
        """Return the events of a branch by the scan whose total they moved, the oldest first."""
        out: dict[uuid.UUID, list[HistoryEvent]] = {}
        if not scan_ids:
            return out
        found = await self.session.execute(
            select(HistoryEvent)
            .where(HistoryEvent.scan_id.in_(scan_ids), HistoryEvent.branch_id == branch_id)
            .order_by(HistoryEvent.at, HistoryEvent.id)
        )
        for event in found.scalars():
            out.setdefault(event.scan_id, []).append(event)
        return out

    async def load_keys(self, events: Iterable[HistoryEvent]) -> dict[uuid.UUID, uuid.UUID]:
        """Return the agent key behind each load version that no person saved, by event id."""
        versions = {
            e.id: e.definition_set_version_id
            for e in events
            if e.definition_set_version_id is not None
        }
        if not versions:
            return {}
        version = DefinitionSetVersion
        found = await self.session.execute(
            select(version.id, version.created_by_agent_key_id).where(
                version.id.in_(versions.values()), version.created_by_agent_key_id.is_not(None)
            )
        )
        keys = {i: key for i, key in found.all() if key is not None}
        return {event: keys[v] for event, v in versions.items() if v in keys}

    async def last_event(
        self, scan_id: uuid.UUID, *, until: datetime | None = None
    ) -> HistoryEvent | None:
        """Return the newest event measured on a scan, or the newest before ``until``."""
        query = select(HistoryEvent).where(HistoryEvent.scan_id == scan_id)
        if until is not None:
            query = query.where(HistoryEvent.at < until)
        found = await self.session.execute(
            query.order_by(HistoryEvent.at.desc(), HistoryEvent.id.desc()).limit(1)
        )
        return found.scalar_one_or_none()

    async def scan_counts(self, project_id: uuid.UUID) -> dict[uuid.UUID, int]:
        """Return how many scans were made on each branch."""
        found = await self.session.execute(
            select(Scan.branch_id, func.count())
            .where(Scan.project_id == project_id, Scan.branch_id.is_not(None))
            .group_by(Scan.branch_id)
        )
        return {b: int(count) for b, count in found.all() if b is not None}

    async def scans(self, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Scan]:
        """Return scans by id."""
        if not ids:
            return {}
        found = await self.session.execute(select(Scan).where(Scan.id.in_(ids)))
        return {s.id: s for s in found.scalars()}

    async def by_content_id(self, project_id: uuid.UUID, content_id: str) -> Scan | None:
        """Return the scan with this content id."""
        found = await self.session.execute(
            select(Scan).where(Scan.project_id == project_id, Scan.content_id == content_id)
        )
        return found.scalar_one_or_none()

    # -- deployment settings ---------------------------------------------------------------------

    async def deployment_settings(self, project_id: uuid.UUID) -> DeploymentSettings | None:
        """Return the project's deployment settings, when it has some."""
        return await self.session.get(DeploymentSettings, project_id)

    async def drop_unused_branch(self, branch_id: uuid.UUID) -> None:
        """Delete a branch that was made for a scan that could not be read."""
        used = select(Scan.id).where(Scan.branch_id == branch_id, Scan.content_id.is_not(None))
        await self.session.execute(
            delete(Branch).where(
                Branch.id == branch_id,
                Branch.protected.is_(False),
                Branch.head_scan_id.is_(None),
                Branch.from_scan_id.is_(None),
                ~used.exists(),
            )
        )
