"""Definition sets, their versions and benchmark entries."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import BenchmarkEntry, DefinitionSet, DefinitionSetVersion
from stackweight_server.db.models.enums import BenchmarkScope


class DefinitionRepository:
    """Reads and writes definition sets and their versions."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def get_set(self, set_id: uuid.UUID) -> DefinitionSet | None:
        """Return the definition set with this id."""
        return await self.session.get(DefinitionSet, set_id)

    async def add_set(self, project_id: uuid.UUID, name: str) -> DefinitionSet:
        """Create an empty definition set in a project."""
        dset = DefinitionSet(project_id=project_id, name=name)
        self.session.add(dset)
        await self.session.flush()
        return dset

    async def list_sets(self, project_id: uuid.UUID) -> list[DefinitionSet]:
        """Return a project's definition sets by name."""
        result = await self.session.execute(
            select(DefinitionSet)
            .where(DefinitionSet.project_id == project_id)
            .order_by(DefinitionSet.name)
        )
        return list(result.scalars())

    async def versions_by_set(
        self, project_id: uuid.UUID
    ) -> dict[uuid.UUID, list[DefinitionSetVersion]]:
        """Return every version of every definition set in a project, oldest first per set.

        One query for the whole project, so listing sets does not cost a query per set.
        """
        result = await self.session.execute(
            select(DefinitionSetVersion)
            .where(
                DefinitionSetVersion.set_id.in_(
                    select(DefinitionSet.id).where(DefinitionSet.project_id == project_id)
                )
            )
            .order_by(DefinitionSetVersion.set_id, DefinitionSetVersion.version)
        )
        found: dict[uuid.UUID, list[DefinitionSetVersion]] = {}
        for version in result.scalars():
            found.setdefault(version.set_id, []).append(version)
        return found

    async def add_version(
        self,
        set_id: uuid.UUID,
        source_yaml: str,
        compiled: dict[str, Any],
        *,
        created_by: uuid.UUID | None,
        created_by_agent_key_id: uuid.UUID | None = None,
        message: str | None = None,
        branch_id: uuid.UUID | None = None,
    ) -> DefinitionSetVersion:
        """Store the next version of a definition set.

        Two concurrent writers cannot store the same version number: the unique constraint on
        ``(set_id, version)`` makes the second one fail.
        """
        current = await self.session.execute(
            select(func.coalesce(func.max(DefinitionSetVersion.version), 0)).where(
                DefinitionSetVersion.set_id == set_id
            )
        )
        version = DefinitionSetVersion(
            set_id=set_id,
            version=int(current.scalar_one()) + 1,
            source_yaml=source_yaml,
            compiled=compiled,
            created_by=created_by,
            created_by_agent_key_id=created_by_agent_key_id,
            message=message,
            branch_id=branch_id,
            shared=branch_id is None,
        )
        self.session.add(version)
        await self.session.flush()
        return version

    async def latest_version(self, set_id: uuid.UUID) -> DefinitionSetVersion | None:
        """Return the newest version of a definition set that the whole project uses.

        A version pushed on a branch counts only there, until the branch is merged.
        """
        result = await self.session.execute(
            select(DefinitionSetVersion)
            .where(DefinitionSetVersion.set_id == set_id, DefinitionSetVersion.shared.is_(True))
            .order_by(DefinitionSetVersion.version.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def latest_on_branch(
        self, project_id: uuid.UUID, branch_id: uuid.UUID
    ) -> DefinitionSetVersion | None:
        """Return the newest version pushed on a branch."""
        result = await self.session.execute(
            select(DefinitionSetVersion)
            .join(DefinitionSet, DefinitionSet.id == DefinitionSetVersion.set_id)
            .where(
                DefinitionSet.project_id == project_id,
                DefinitionSetVersion.branch_id == branch_id,
            )
            .order_by(DefinitionSetVersion.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def first_after(
        self, project_id: uuid.UUID, branch_ids: Collection[uuid.UUID], moment: datetime
    ) -> datetime | None:
        """Return when the first version of these branches after ``moment`` was pushed."""
        found = await self.session.scalar(
            select(func.min(DefinitionSetVersion.created_at))
            .join(DefinitionSet, DefinitionSet.id == DefinitionSetVersion.set_id)
            .where(
                DefinitionSet.project_id == project_id,
                DefinitionSetVersion.branch_id.in_(branch_ids),
                DefinitionSetVersion.created_at > moment,
            )
        )
        return found if isinstance(found, datetime) else None

    async def shared_at(self, set_id: uuid.UUID, moment: datetime) -> DefinitionSetVersion | None:
        """Return the version the whole project used at a time."""
        result = await self.session.execute(
            select(DefinitionSetVersion)
            .where(
                DefinitionSetVersion.set_id == set_id,
                DefinitionSetVersion.shared.is_(True),
                DefinitionSetVersion.created_at <= moment,
            )
            .order_by(DefinitionSetVersion.version.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()


class BenchmarkRepository:
    """Reads and writes benchmark entries."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def add(
        self,
        *,
        scope: BenchmarkScope,
        project_id: uuid.UUID | None,
        entry_id: str,
        match: dict[str, Any],
        dimension: str,
        capacity: Decimal,
        unit: str,
        method: str,
        source: dict[str, Any],
        library_version: str | None = None,
    ) -> BenchmarkEntry:
        """Store one benchmark entry."""
        entry = BenchmarkEntry(
            scope=scope,
            project_id=project_id,
            entry_id=entry_id,
            match=match,
            dimension=dimension,
            capacity=capacity,
            unit=unit,
            method=method,
            source=source,
            library_version=library_version,
        )
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def list_library(self) -> list[BenchmarkEntry]:
        """Return the built-in library entries by entry id."""
        result = await self.session.execute(
            select(BenchmarkEntry)
            .where(BenchmarkEntry.scope == BenchmarkScope.LIBRARY)
            .order_by(BenchmarkEntry.entry_id)
        )
        return list(result.scalars())

    async def list_for_project(self, project_id: uuid.UUID) -> list[BenchmarkEntry]:
        """Return the entries imported into a project, by entry id."""
        result = await self.session.execute(
            select(BenchmarkEntry)
            .where(
                BenchmarkEntry.scope == BenchmarkScope.PROJECT,
                BenchmarkEntry.project_id == project_id,
            )
            .order_by(BenchmarkEntry.entry_id)
        )
        return list(result.scalars())
