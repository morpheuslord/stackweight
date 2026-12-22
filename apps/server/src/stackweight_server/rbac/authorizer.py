"""Answers "may this caller do this?" for organisations and projects."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.auth.principal import Principal
from stackweight_server.db.models import Project, User
from stackweight_server.org_settings import OrgSettings
from stackweight_server.problems import ForbiddenProblem, NotFoundProblem
from stackweight_server.rbac.permissions import OrgRole, Permission, ProjectRole
from stackweight_server.rbac.policy import (
    ORG_ROLE_PERMISSIONS,
    PROJECT_PERMISSIONS,
    PROJECT_ROLE_PERMISSIONS,
    SUPERADMIN_PERMISSIONS,
    agent_key_permissions,
)
from stackweight_server.repositories.orgs import OrgRepository
from stackweight_server.repositories.projects import GrantRepository, ProjectRepository

_NONE: frozenset[Permission] = frozenset()

#: Project roles from the most to the least permissive.
_ROLE_ORDER = (ProjectRole.MAINTAINER, ProjectRole.EDITOR, ProjectRole.VIEWER)


@dataclass(frozen=True, slots=True)
class _OrgAccess:
    permissions: frozenset[Permission]
    role: OrgRole | None
    mfa_blocked: bool


@dataclass(frozen=True, slots=True)
class ProjectAccess:
    """A caller's effective access to one project.

    Attributes:
        permissions: Every project permission the caller holds there.
        role: The highest project role that reaches the caller, counting an organisation
            owner or admin as a maintainer; ``None`` when no role reaches them (an agent key,
            or a member with no grant).
    """

    permissions: frozenset[Permission]
    role: ProjectRole | None


_NO_ACCESS = ProjectAccess(_NONE, None)


def _combine(org: _OrgAccess, roles: Iterable[ProjectRole]) -> ProjectAccess:
    """Join the caller's organisation role with the project roles their grants give."""
    if org.role is None:
        return _NO_ACCESS
    perms = set(org.permissions & PROJECT_PERMISSIONS)
    held = set(roles)
    for role in held:
        perms |= PROJECT_ROLE_PERMISSIONS[role]
    held |= {r for r in _ROLE_ORDER if PROJECT_ROLE_PERMISSIONS[r] <= org.permissions}
    top = next((r for r in _ROLE_ORDER if r in held), None)
    return ProjectAccess(frozenset(perms), top)


def is_own_agent_project(principal: Principal, project_id: uuid.UUID) -> bool:
    """Whether the caller is an agent key of this project (it knows the project exists)."""
    return principal.kind == "agent_key" and principal.agent_project_id == project_id


class Authorizer:
    """Computes a caller's effective permissions and enforces them.

    Deny by default: a caller who cannot read an object gets 404 (so its existence does not
    leak); a caller who can read it but lacks the action gets 403. Results are cached for the
    life of the instance, which is one request.

    Args:
        session: Database session used for membership and grant lookups.
    """

    def __init__(self, session: AsyncSession) -> None:
        """Start with empty caches."""
        self._session = session
        self._orgs = OrgRepository(session)
        self._projects = ProjectRepository(session)
        self._grants = GrantRepository(session)
        self._org_cache: dict[tuple[uuid.UUID, uuid.UUID], _OrgAccess] = {}
        self._project_cache: dict[tuple[Principal, uuid.UUID], ProjectAccess] = {}
        self._project_orgs: dict[uuid.UUID, uuid.UUID | None] = {}

    @staticmethod
    def instance_permissions(principal: Principal) -> frozenset[Permission]:
        """Return the instance permissions of a caller (only superadmins have any)."""
        if principal.kind == "user" and principal.is_superadmin:
            return SUPERADMIN_PERMISSIONS
        return _NONE

    def require_instance(self, principal: Principal, permission: Permission) -> None:
        """Refuse with 403 unless the caller holds an instance permission."""
        if permission not in self.instance_permissions(principal):
            raise ForbiddenProblem("This action needs instance administration rights.")

    async def org_permissions(
        self, principal: Principal, org_id: uuid.UUID
    ) -> frozenset[Permission]:
        """Return the caller's permissions in an organisation (empty for non-members)."""
        return (await self._org_access(principal, org_id)).permissions

    async def org_role(self, principal: Principal, org_id: uuid.UUID) -> OrgRole | None:
        """Return the caller's role in an organisation, or ``None`` when not a member."""
        return (await self._org_access(principal, org_id)).role

    async def project_permissions(
        self, principal: Principal, project_id: uuid.UUID
    ) -> frozenset[Permission]:
        """Return the caller's permissions on a project.

        The union of the project permissions of the caller's organisation role and of every
        grant that reaches them, directly or through a team. Grants count only while the user
        is a member of the project's organisation. An agent key holds ``scan.submit`` on its
        own project and nothing else.
        """
        return (await self.project_access(principal, project_id)).permissions

    async def project_access(self, principal: Principal, project_id: uuid.UUID) -> ProjectAccess:
        """Return the caller's permissions and effective role on one project."""
        key = (principal, project_id)
        if key in self._project_cache:
            return self._project_cache[key]
        access = await self._compute_project(principal, project_id)
        self._project_cache[key] = access
        return access

    async def projects_access(
        self, principal: Principal, projects: Sequence[Project]
    ) -> dict[uuid.UUID, ProjectAccess]:
        """Return the caller's access to many projects with a fixed number of queries.

        Gives the same answer as :meth:`project_access` for each project: one membership read
        per organisation (cached) and one grant read per organisation, however many projects
        are listed. The results also fill the per-request cache.
        """
        found: dict[uuid.UUID, ProjectAccess] = {}
        pending: dict[uuid.UUID, list[Project]] = {}
        for project in projects:
            self._project_orgs[project.id] = project.org_id
            cached = self._project_cache.get((principal, project.id))
            if cached is not None:
                found[project.id] = cached
            elif principal.kind == "agent_key" or principal.user_id is None:
                found[project.id] = self._agent_access(principal, project.id)
            else:
                pending.setdefault(project.org_id, []).append(project)
        for org_id, rows in pending.items():
            org = await self._org_access(principal, org_id)
            roles: dict[uuid.UUID, set[ProjectRole]] = {}
            if org.role is not None and principal.user_id is not None:
                roles = await self._grants.roles_for_user_by_project(org_id, principal.user_id)
            for project in rows:
                found[project.id] = _combine(org, roles.get(project.id, ()))
        for project_id, access in found.items():
            self._project_cache[(principal, project_id)] = access
        return found

    async def require_org(
        self, principal: Principal, org_id: uuid.UUID, permission: Permission
    ) -> None:
        """Refuse unless the caller holds ``permission`` in the organisation.

        Raises:
            NotFoundProblem: The caller cannot read the organisation, or it does not exist.
            ForbiddenProblem: The caller can read it but lacks ``permission``, or the
                organisation requires a second factor the user has not set up.
        """
        access = await self._org_access(principal, org_id)
        self._decide(access.permissions, permission, Permission.ORG_READ, "organisation")
        self._check_mfa(access)

    async def require_project(
        self, principal: Principal, project_id: uuid.UUID, permission: Permission
    ) -> None:
        """Refuse unless the caller holds ``permission`` on the project.

        Raises:
            NotFoundProblem: The caller cannot read the project, or it does not exist.
            ForbiddenProblem: The caller can read it but lacks ``permission``, or its
                organisation requires a second factor the user has not set up, or the caller
                is an agent key of this project whose scopes do not give ``permission``.
        """
        perms = await self.project_permissions(principal, project_id)
        if is_own_agent_project(principal, project_id) and permission not in perms:
            raise ForbiddenProblem(
                "This agent key's scopes do not allow this action.",
                extra={"code": "agent_key_scope_missing"},
            )
        self._decide(perms, permission, Permission.PROJECT_READ, "project")
        org_id = self._project_orgs.get(project_id)
        if principal.kind == "user" and org_id is not None:
            self._check_mfa(await self._org_access(principal, org_id))

    @staticmethod
    def _decide(
        perms: frozenset[Permission], wanted: Permission, read: Permission, noun: str
    ) -> None:
        if wanted in perms:
            return
        if read in perms:
            raise ForbiddenProblem(f"Your role does not allow this action on the {noun}.")
        raise NotFoundProblem(f"The {noun} does not exist or you cannot see it.")

    @staticmethod
    def _check_mfa(access: _OrgAccess) -> None:
        if access.mfa_blocked:
            raise ForbiddenProblem(
                "This organisation requires two-factor authentication. "
                "Set up an authenticator app to continue.",
                extra={"code": "mfa_enrolment_required"},
            )

    async def _org_access(self, principal: Principal, org_id: uuid.UUID) -> _OrgAccess:
        if principal.kind != "user" or principal.user_id is None:
            return _OrgAccess(_NONE, None, mfa_blocked=False)
        key = (principal.user_id, org_id)
        cached = self._org_cache.get(key)
        if cached is not None:
            return cached
        access = await self._compute_org(principal.user_id, org_id)
        self._org_cache[key] = access
        return access

    async def _compute_org(self, user_id: uuid.UUID, org_id: uuid.UUID) -> _OrgAccess:
        member = await self._orgs.get_member(org_id, user_id)
        org = await self._orgs.get(org_id) if member is not None else None
        if member is None or org is None:
            return _OrgAccess(_NONE, None, mfa_blocked=False)
        settings = OrgSettings.of(org.settings)
        perms = ORG_ROLE_PERMISSIONS[member.role]
        if member.role is OrgRole.MEMBER and settings.members_can_create_projects:
            perms = perms | {Permission.PROJECT_CREATE}
        blocked = False
        if settings.require_mfa:
            user = await self._session.get(User, user_id)
            blocked = user is None or not user.totp_enabled
        return _OrgAccess(frozenset(perms), member.role, mfa_blocked=blocked)

    @staticmethod
    def _agent_access(principal: Principal, project_id: uuid.UUID) -> ProjectAccess:
        if principal.kind == "agent_key" and principal.agent_project_id == project_id:
            return ProjectAccess(agent_key_permissions(principal.agent_scopes), None)
        return _NO_ACCESS

    async def _compute_project(self, principal: Principal, project_id: uuid.UUID) -> ProjectAccess:
        if principal.kind == "agent_key" or principal.user_id is None:
            return self._agent_access(principal, project_id)
        project = await self._project(project_id)
        if project is None:
            return _NO_ACCESS
        access = await self._org_access(principal, project.org_id)
        if access.role is None:
            return _NO_ACCESS
        return _combine(access, await self._grants.roles_for_user(project_id, principal.user_id))

    async def _project(self, project_id: uuid.UUID) -> Project | None:
        project = await self._projects.get(project_id)
        self._project_orgs[project_id] = project.org_id if project else None
        return project
