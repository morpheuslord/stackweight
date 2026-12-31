"""Projects, access grants and agent keys."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import (
    AgentKey,
    OrgMember,
    Project,
    ProjectGrant,
    Scan,
    TeamMember,
)
from stackweight_server.db.models.history import MAIN_BRANCH
from stackweight_server.rbac.permissions import AgentKeyScope, ProjectRole, SubjectType
from stackweight_server.repositories.history import HistoryRepository


@dataclass(frozen=True, slots=True)
class GrantSpec:
    """One grant in a full replacement list."""

    subject_type: SubjectType
    subject_id: uuid.UUID
    role: ProjectRole


def _grant_reaches_user(user_id: uuid.UUID) -> ColumnElement[bool]:
    team_ids = select(TeamMember.team_id).where(TeamMember.user_id == user_id)
    return or_(
        (ProjectGrant.subject_type == SubjectType.USER) & (ProjectGrant.subject_id == user_id),
        (ProjectGrant.subject_type == SubjectType.TEAM) & ProjectGrant.subject_id.in_(team_ids),
    )


class ProjectRepository:
    """Reads and writes projects."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def get(self, project_id: uuid.UUID) -> Project | None:
        """Return the project with this id."""
        return await self.session.get(Project, project_id)

    async def get_by_slug(self, org_id: uuid.UUID, slug: str) -> Project | None:
        """Return a project by its slug inside an organisation."""
        result = await self.session.execute(
            select(Project).where(Project.org_id == org_id, Project.slug == slug)
        )
        return result.scalar_one_or_none()

    async def add(
        self, org_id: uuid.UUID, name: str, slug: str, created_by: uuid.UUID | None = None
    ) -> Project:
        """Create a project with its branch ``main``, recording who created it."""
        project = Project(org_id=org_id, name=name, slug=slug, settings={}, created_by=created_by)
        self.session.add(project)
        await self.session.flush()
        await HistoryRepository(self.session).add_branch(project.id, MAIN_BRANCH, protected=True)
        return project

    async def list_for_org(self, org_id: uuid.UUID) -> list[Project]:
        """Return every project in an organisation by name."""
        result = await self.session.execute(
            select(Project).where(Project.org_id == org_id).order_by(Project.name)
        )
        return list(result.scalars())

    async def list_for_orgs(self, org_ids: Collection[uuid.UUID]) -> list[Project]:
        """Return every project of several organisations by name."""
        result = await self.session.execute(
            select(Project).where(Project.org_id.in_(org_ids)).order_by(Project.name, Project.id)
        )
        return list(result.scalars())

    async def list_granted_to_user(self, org_id: uuid.UUID, user_id: uuid.UUID) -> list[Project]:
        """Return projects in an organisation that a grant reaches, directly or by team."""
        result = await self.session.execute(
            select(Project)
            .where(
                Project.org_id == org_id,
                Project.id.in_(select(ProjectGrant.project_id).where(_grant_reaches_user(user_id))),
            )
            .order_by(Project.name)
        )
        return list(result.scalars())

    async def scan_ids(self, project_id: uuid.UUID) -> list[uuid.UUID]:
        """Return the ids of a project's scans, for removing their files from disk."""
        result = await self.session.execute(select(Scan.id).where(Scan.project_id == project_id))
        return list(result.scalars())


class GrantRepository:
    """Reads and writes project access grants."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def list_for_project(self, project_id: uuid.UUID) -> list[ProjectGrant]:
        """Return a project's grants, oldest first."""
        result = await self.session.execute(
            select(ProjectGrant)
            .where(ProjectGrant.project_id == project_id)
            .order_by(ProjectGrant.id)
        )
        return list(result.scalars())

    async def replace(self, project_id: uuid.UUID, grants: list[GrantSpec]) -> list[ProjectGrant]:
        """Make the project's grants exactly ``grants``.

        Grants that already exist with the same subject keep their id; their role is updated.
        """
        existing = {
            (g.subject_type, g.subject_id): g for g in await self.list_for_project(project_id)
        }
        wanted = {(g.subject_type, g.subject_id): g for g in grants}
        for key, grant in existing.items():
            if key not in wanted:
                await self.session.delete(grant)
        for key, spec in wanted.items():
            current = existing.get(key)
            if current is None:
                self.session.add(
                    ProjectGrant(
                        project_id=project_id,
                        subject_type=spec.subject_type,
                        subject_id=spec.subject_id,
                        role=spec.role,
                    )
                )
            elif current.role != spec.role:
                current.role = spec.role
        await self.session.flush()
        return await self.list_for_project(project_id)

    async def get(self, grant_id: uuid.UUID) -> ProjectGrant | None:
        """Return the grant with this id."""
        return await self.session.get(ProjectGrant, grant_id)

    async def delete(self, grant_id: uuid.UUID) -> None:
        """Delete one grant."""
        await self.session.execute(
            delete(ProjectGrant)
            .execution_options(synchronize_session="fetch")
            .where(ProjectGrant.id == grant_id)
        )

    async def delete_for_subject(self, subject_type: SubjectType, subject_id: uuid.UUID) -> None:
        """Delete every grant held by one user or team."""
        await self.session.execute(
            delete(ProjectGrant)
            .execution_options(synchronize_session="fetch")
            .where(ProjectGrant.subject_type == subject_type, ProjectGrant.subject_id == subject_id)
        )

    async def delete_user_grants_in_org(self, org_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Delete a user's direct grants on every project of one organisation."""
        await self.session.execute(
            delete(ProjectGrant)
            .execution_options(synchronize_session="fetch")
            .where(
                ProjectGrant.subject_type == SubjectType.USER,
                ProjectGrant.subject_id == user_id,
                ProjectGrant.project_id.in_(select(Project.id).where(Project.org_id == org_id)),
            )
        )

    async def roles_for_user(self, project_id: uuid.UUID, user_id: uuid.UUID) -> set[ProjectRole]:
        """Return every project role that reaches a user, directly or through a team."""
        result = await self.session.execute(
            select(ProjectGrant.role).where(
                ProjectGrant.project_id == project_id, _grant_reaches_user(user_id)
            )
        )
        return set(result.scalars())

    async def directly_granted_projects(
        self, org_id: uuid.UUID, user_id: uuid.UUID
    ) -> set[uuid.UUID]:
        """Return the projects of one organisation where the user holds a grant of their own.

        Grants that reach the user only through a team are not counted.
        """
        result = await self.session.execute(
            select(ProjectGrant.project_id).where(
                ProjectGrant.project_id.in_(select(Project.id).where(Project.org_id == org_id)),
                ProjectGrant.subject_type == SubjectType.USER,
                ProjectGrant.subject_id == user_id,
            )
        )
        return set(result.scalars())

    async def roles_for_user_by_project(
        self, org_id: uuid.UUID, user_id: uuid.UUID
    ) -> dict[uuid.UUID, set[ProjectRole]]:
        """Return the project roles that reach a user on each project of one organisation.

        One query for the whole organisation; projects with no grant for the user are absent.
        """
        result = await self.session.execute(
            select(ProjectGrant.project_id, ProjectGrant.role).where(
                ProjectGrant.project_id.in_(select(Project.id).where(Project.org_id == org_id)),
                _grant_reaches_user(user_id),
            )
        )
        roles: dict[uuid.UUID, set[ProjectRole]] = {}
        for project_id, role in result.all():
            roles.setdefault(project_id, set()).add(role)
        return roles


class AgentKeyRepository:
    """Reads and writes agent keys."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def add(
        self,
        project_id: uuid.UUID | None,
        name: str,
        prefix: str,
        key_hash: str,
        expires_at: datetime,
        created_by: uuid.UUID | None,
        scopes: list[str] | None = None,
        *,
        user_id: uuid.UUID | None = None,
    ) -> AgentKey:
        """Create an agent key record for a project or a person. The plaintext is not stored."""
        key = AgentKey(
            scopes=scopes or [AgentKeyScope.SCAN_SUBMIT.value],
            project_id=project_id,
            user_id=user_id,
            name=name,
            prefix=prefix,
            key_hash=key_hash,
            expires_at=expires_at,
            created_by=created_by,
        )
        self.session.add(key)
        await self.session.flush()
        return key

    async def get(self, key_id: uuid.UUID) -> AgentKey | None:
        """Return the agent key with this id."""
        return await self.session.get(AgentKey, key_id)

    async def get_by_prefix(self, prefix: str) -> AgentKey | None:
        """Return the agent key with this visible prefix."""
        result = await self.session.execute(select(AgentKey).where(AgentKey.prefix == prefix))
        return result.scalar_one_or_none()

    async def count_for_project(self, project_id: uuid.UUID) -> int:
        """Return how many agent keys a project has, revoked ones included."""
        result = await self.session.execute(
            select(func.count()).select_from(AgentKey).where(AgentKey.project_id == project_id)
        )
        return int(result.scalar_one())

    async def list_for_project(self, project_id: uuid.UUID) -> list[AgentKey]:
        """Return a project's agent keys and the personal keys that sent it scans, oldest first."""
        used = select(Scan.created_by_agent_key_id).where(Scan.project_id == project_id)
        result = await self.session.execute(
            select(AgentKey)
            .where(
                or_(
                    AgentKey.project_id == project_id,
                    AgentKey.user_id.is_not(None) & AgentKey.id.in_(used),
                )
            )
            .order_by(AgentKey.id)
        )
        return list(result.scalars())

    async def list_scanners(self) -> list[AgentKey]:
        """Return the keys of scanners for every project, oldest first."""
        result = await self.session.execute(
            select(AgentKey)
            .where(AgentKey.project_id.is_(None), AgentKey.user_id.is_(None))
            .order_by(AgentKey.id)
        )
        return list(result.scalars())

    async def with_scope(self, org_id: uuid.UUID, scope: AgentKeyScope) -> list[AgentKey]:
        """Return the working personal keys with a scope of an organisation's members."""
        members = select(OrgMember.user_id).where(OrgMember.org_id == org_id)
        result = await self.session.execute(
            select(AgentKey)
            .where(
                AgentKey.user_id.in_(members),
                AgentKey.scopes.contains([scope.value]),
                AgentKey.revoked_at.is_(None),
                AgentKey.expires_at > func.now(),
            )
            .order_by(AgentKey.id)
        )
        return list(result.scalars())

    async def list_for_user(self, user_id: uuid.UUID) -> list[AgentKey]:
        """Return a person's keys, the newest first."""
        result = await self.session.execute(
            select(AgentKey).where(AgentKey.user_id == user_id).order_by(AgentKey.id.desc())
        )
        return list(result.scalars())
