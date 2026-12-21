"""Instance-wide reads for superadmins: every user and every organisation."""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import Organisation, OrgMember, Project, User


@dataclass(frozen=True, slots=True)
class OrgCounts:
    """An organisation with how many members and projects it has."""

    org: Organisation
    member_count: int
    project_count: int


class InstanceRepository:
    """Reads across organisations. Callers check instance permissions first."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def list_users(self) -> list[User]:
        """Return every user, by email."""
        result = await self.session.execute(select(User).order_by(User.email))
        return list(result.scalars().all())

    async def org_slugs_by_user(self, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
        """Return the slugs of the organisations each user belongs to, in one query."""
        if not user_ids:
            return {}
        result = await self.session.execute(
            select(OrgMember.user_id, Organisation.slug)
            .join(Organisation, Organisation.id == OrgMember.org_id)
            .where(OrgMember.user_id.in_(user_ids))
            .order_by(Organisation.slug)
        )
        slugs: dict[uuid.UUID, list[str]] = defaultdict(list)
        for user_id, slug in result.all():
            slugs[user_id].append(slug)
        return dict(slugs)

    async def lock_active_superadmins(self) -> set[uuid.UUID]:
        """Lock the rows of every enabled superadmin and return their ids.

        The lock lasts until the transaction ends, so two administrators cannot remove each
        other's rights at the same moment and leave the instance with none.
        """
        result = await self.session.execute(
            select(User.id)
            .where(User.is_superadmin.is_(True), User.disabled_at.is_(None))
            .with_for_update()
        )
        return set(result.scalars().all())

    async def list_orgs(self) -> list[OrgCounts]:
        """Return every organisation with member and project counts, by name, in one query."""
        members = (
            select(func.count())
            .select_from(OrgMember)
            .where(OrgMember.org_id == Organisation.id)
            .correlate(Organisation)
            .scalar_subquery()
        )
        projects = (
            select(func.count())
            .select_from(Project)
            .where(Project.org_id == Organisation.id)
            .correlate(Organisation)
            .scalar_subquery()
        )
        result = await self.session.execute(
            select(Organisation, members, projects).order_by(Organisation.name, Organisation.slug)
        )
        return [OrgCounts(org, int(m), int(p)) for org, m, p in result.all()]
