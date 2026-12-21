"""Projects, their access grants and agent keys."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from stackweight_server.auth.agent_keys import AgentKeyService
from stackweight_server.db.models import AgentKey, Project, ProjectGrant
from stackweight_server.problems import ConflictProblem, NotFoundProblem, UnprocessableProblem
from stackweight_server.project_settings import ProjectSettings
from stackweight_server.rbac.authorizer import ProjectAccess
from stackweight_server.rbac.permissions import OrgRole, Permission, ProjectRole, SubjectType
from stackweight_server.repositories.orgs import OrgRepository, TeamRepository
from stackweight_server.repositories.projects import (
    AgentKeyRepository,
    GrantRepository,
    GrantSpec,
    ProjectRepository,
)
from stackweight_server.repositories.summaries import BaselineSummary, SummaryRepository
from stackweight_server.services.context import ServiceContext

_SLUG_TAKEN = "A project with that slug already exists in this organisation."


def _invalid(exc: ValidationError, message: str) -> UnprocessableProblem:
    errors = [{"loc": [str(p) for p in e["loc"]], "msg": e["msg"]} for e in exc.errors()]
    return UnprocessableProblem(message, extra={"errors": errors})


class ProjectService:
    """Project, grant and agent key endpoints. Every method checks permissions first.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and its repositories."""
        self.ctx = ctx
        self.projects = ProjectRepository(ctx.db)
        self.grants = GrantRepository(ctx.db)

    async def list_for_org(self, org_id: uuid.UUID) -> list[Project]:
        """Return the projects the caller can read in an organisation."""
        auth, principal = self.ctx.authorizer, self.ctx.principal
        await auth.require_org(principal, org_id, Permission.ORG_READ)
        if Permission.PROJECT_READ in await auth.org_permissions(principal, org_id):
            return await self.projects.list_for_org(org_id)
        return await self.projects.list_granted_to_user(org_id, self.ctx.user_id)

    async def list_with_baselines(
        self, org_id: uuid.UUID
    ) -> list[tuple[Project, ProjectAccess, BaselineSummary | None]]:
        """Return the readable projects with the caller's access and latest baseline figures.

        The number of queries does not depend on how many projects there are.
        """
        projects = await self.list_for_org(org_id)
        access = await self.ctx.authorizer.projects_access(self.ctx.principal, projects)
        baselines = await SummaryRepository(self.ctx.db).latest_baselines([p.id for p in projects])
        return [(p, access[p.id], baselines.get(p.id)) for p in projects]

    async def baseline(self, project_id: uuid.UUID) -> BaselineSummary | None:
        """Return the latest baseline figures of a project the caller has already read."""
        found = await SummaryRepository(self.ctx.db).latest_baselines([project_id])
        return found.get(project_id)

    async def create(self, org_id: uuid.UUID, name: str, slug: str) -> Project:
        """Create a project. A member who creates one becomes its maintainer."""
        auth, principal = self.ctx.authorizer, self.ctx.principal
        await auth.require_org(principal, org_id, Permission.PROJECT_CREATE)
        if await self.projects.get_by_slug(org_id, slug) is not None:
            raise ConflictProblem(_SLUG_TAKEN)
        project = await self.projects.add(org_id, name, slug)
        project.settings = ProjectSettings().model_dump(mode="json")
        if await auth.org_role(principal, org_id) is OrgRole.MEMBER:
            await self.grants.replace(
                project.id, [GrantSpec(SubjectType.USER, self.ctx.user_id, ProjectRole.MAINTAINER)]
            )
        await self.ctx.audit(
            "project.created", "project", project.id, org_id=org_id, data={"slug": slug}
        )
        try:
            await self.ctx.commit()
        except IntegrityError as exc:
            await self.ctx.db.rollback()
            raise ConflictProblem(_SLUG_TAKEN) from exc
        return project

    async def get(self, project_id: uuid.UUID) -> tuple[Project, ProjectAccess]:
        """Return a project and the caller's role and permissions on it."""
        project = await self.require(project_id, Permission.PROJECT_READ)
        access = await self.ctx.authorizer.project_access(self.ctx.principal, project_id)
        return project, access

    async def update(
        self, project_id: uuid.UUID, *, name: str | None, settings: dict[str, Any] | None
    ) -> Project:
        """Rename a project or change some of its settings."""
        project = await self.require(project_id, Permission.PROJECT_SETTINGS_UPDATE)
        changed: list[str] = []
        if name is not None and name != project.name:
            project.name = name
            changed.append("name")
        if settings:
            merged = {**ProjectSettings.of(project.settings).model_dump(mode="json"), **settings}
            try:
                new = ProjectSettings.model_validate(merged)
            except ValidationError as exc:
                raise _invalid(exc, "One of the settings is not valid.") from exc
            project.settings = new.model_dump(mode="json")
            changed.extend(f"settings.{key}" for key in sorted(settings))
        await self.ctx.audit(
            "project.updated",
            "project",
            project.id,
            org_id=project.org_id,
            data={"changed": changed},
        )
        await self.ctx.commit()
        return project

    async def delete(self, project_id: uuid.UUID) -> None:
        """Delete a project with its scans, scenarios, grants and keys."""
        project = await self.require(project_id, Permission.PROJECT_DELETE)
        await self.ctx.audit(
            "project.deleted",
            "project",
            project.id,
            org_id=project.org_id,
            data={"slug": project.slug},
        )
        await self.ctx.db.delete(project)
        await self.ctx.commit()

    async def list_grants(self, project_id: uuid.UUID) -> list[ProjectGrant]:
        """Return a project's grants."""
        await self.require(project_id, Permission.PROJECT_READ)
        return await self.grants.list_for_project(project_id)

    async def replace_grants(
        self, project_id: uuid.UUID, specs: list[GrantSpec]
    ) -> list[ProjectGrant]:
        """Make the project's grants exactly ``specs``; the same list twice changes nothing.

        Raises:
            UnprocessableProblem: A subject is listed twice, or is not a member or team of the
                project's organisation.
        """
        project = await self.require(project_id, Permission.PROJECT_ACCESS_MANAGE)
        await self._check_subjects(project.org_id, specs)
        before = {
            (g.subject_type, g.subject_id): g.role
            for g in await self.grants.list_for_project(project_id)
        }
        result = await self.grants.replace(project_id, specs)
        after = {(g.subject_type, g.subject_id): g.role for g in result}
        if before != after:
            await self.ctx.audit(
                "project.grants.replaced",
                "project",
                project.id,
                org_id=project.org_id,
                data={
                    "grants": [
                        {"subject_type": t.value, "subject_id": str(i), "role": r.value}
                        for (t, i), r in sorted(after.items(), key=lambda kv: str(kv[0][1]))
                    ]
                },
            )
        await self.ctx.commit()
        return result

    async def delete_grant(self, project_id: uuid.UUID, grant_id: uuid.UUID) -> None:
        """Remove one grant."""
        project = await self.require(project_id, Permission.PROJECT_ACCESS_MANAGE)
        grant = await self.grants.get(grant_id)
        if grant is None or grant.project_id != project_id:
            raise NotFoundProblem("The grant does not exist.")
        await self.grants.delete(grant_id)
        await self.ctx.audit(
            "project.grant.removed",
            "project",
            project.id,
            org_id=project.org_id,
            data={
                "subject_type": grant.subject_type.value,
                "subject_id": str(grant.subject_id),
                "role": grant.role.value,
            },
        )
        await self.ctx.commit()

    async def list_keys(self, project_id: uuid.UUID) -> list[AgentKey]:
        """Return a project's agent keys, without any secret."""
        await self.require(project_id, Permission.AGENTKEY_MANAGE)
        return await AgentKeyRepository(self.ctx.db).list_for_project(project_id)

    async def create_key(
        self, project_id: uuid.UUID, name: str, expires_in_days: int
    ) -> tuple[str, AgentKey]:
        """Create an agent key; return the plaintext, which is shown only now."""
        project = await self.require(project_id, Permission.AGENTKEY_MANAGE)
        token, key = await AgentKeyService(self.ctx.db).generate(
            project, name, created_by=self.ctx.user_id, expires_in_days=expires_in_days
        )
        await self.ctx.audit(
            "agent_key.created",
            "agent_key",
            key.id,
            org_id=project.org_id,
            data={"name": name, "prefix": key.prefix, "expires_at": key.expires_at.isoformat()},
        )
        await self.ctx.commit()
        return token, key

    async def revoke_key(self, project_id: uuid.UUID, key_id: uuid.UUID) -> None:
        """Revoke an agent key. It stops working at once."""
        project = await self.require(project_id, Permission.AGENTKEY_MANAGE)
        key = await AgentKeyRepository(self.ctx.db).get(key_id)
        if key is None or key.project_id != project_id:
            raise NotFoundProblem("The agent key does not exist.")
        await AgentKeyService(self.ctx.db).revoke(key_id)
        await self.ctx.audit(
            "agent_key.revoked",
            "agent_key",
            key.id,
            org_id=project.org_id,
            data={"prefix": key.prefix},
        )
        await self.ctx.commit()

    async def require(self, project_id: uuid.UUID, permission: Permission) -> Project:
        """Check ``permission`` on a project and return it."""
        await self.ctx.authorizer.require_project(self.ctx.principal, project_id, permission)
        project = await self.projects.get(project_id)
        if project is None:  # pragma: no cover - the authoriser already answered 404
            raise NotFoundProblem("The project does not exist or you cannot see it.")
        return project

    async def _check_subjects(self, org_id: uuid.UUID, specs: list[GrantSpec]) -> None:
        keys = [(s.subject_type, s.subject_id) for s in specs]
        if len(set(keys)) != len(keys):
            raise UnprocessableProblem(
                "Each user or team can appear only once.", extra={"code": "duplicate_subject"}
            )
        orgs = OrgRepository(self.ctx.db)
        teams = {t.id for t in await TeamRepository(self.ctx.db).list_for_org(org_id)}
        for spec in specs:
            if spec.subject_type is SubjectType.TEAM:
                ok = spec.subject_id in teams
            else:
                ok = await orgs.get_member(org_id, spec.subject_id) is not None
            if not ok:
                raise UnprocessableProblem(
                    f"{spec.subject_type.value} {spec.subject_id} is not part of this "
                    "organisation.",
                    extra={"code": "unknown_subject"},
                )
