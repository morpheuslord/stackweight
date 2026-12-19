"""Projects and their access grants."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, Response
from pydantic import BaseModel

from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.schemas import Name, Slug, StrictModel
from stackweight_server.db.models import Project, ProjectGrant
from stackweight_server.project_settings import ProjectSettings
from stackweight_server.rbac.permissions import Permission, ProjectRole, SubjectType
from stackweight_server.repositories.projects import GrantSpec
from stackweight_server.services.projects import ProjectService

router = APIRouter(tags=["projects"])


class ProjectCreateIn(StrictModel):
    """A new project."""

    name: Name
    slug: Slug


class ProjectUpdateIn(StrictModel):
    """Changes to a project. Settings not listed keep their value."""

    name: Name | None = None
    settings: dict[str, Any] | None = None


class ProjectSummaryOut(BaseModel):
    """A project in a list."""

    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    slug: str
    created_at: datetime


class ProjectOut(ProjectSummaryOut):
    """One project, its settings and what the caller may do with it."""

    settings: ProjectSettings
    my_permissions: list[Permission]

    @classmethod
    def of(cls, project: Project, perms: frozenset[Permission]) -> ProjectOut:
        """Build from a row and the caller's permissions."""
        return cls(
            id=project.id,
            org_id=project.org_id,
            name=project.name,
            slug=project.slug,
            created_at=project.created_at,
            settings=ProjectSettings.of(project.settings),
            my_permissions=sorted(perms),
        )


class GrantIn(StrictModel):
    """One grant in the full list sent to ``PUT /grants``."""

    subject_type: SubjectType
    subject_id: uuid.UUID
    role: ProjectRole


class GrantOut(BaseModel):
    """A project role held by a user or a team."""

    id: uuid.UUID
    subject_type: SubjectType
    subject_id: uuid.UUID
    role: ProjectRole

    @classmethod
    def of(cls, grant: ProjectGrant) -> GrantOut:
        """Build from a row."""
        return cls(
            id=grant.id,
            subject_type=grant.subject_type,
            subject_id=grant.subject_id,
            role=grant.role,
        )


def _summary(project: Project) -> ProjectSummaryOut:
    return ProjectSummaryOut(
        id=project.id,
        org_id=project.org_id,
        name=project.name,
        slug=project.slug,
        created_at=project.created_at,
    )


@router.get("/orgs/{org_id}/projects", summary="List projects")
async def list_projects(org_id: uuid.UUID, ctx: Context) -> list[ProjectSummaryOut]:
    """Return the projects in the organisation that the caller can read."""
    return [_summary(p) for p in await ProjectService(ctx).list_for_org(org_id)]


@router.post("/orgs/{org_id}/projects", status_code=201, summary="Create a project")
async def create_project(org_id: uuid.UUID, body: ProjectCreateIn, ctx: Context) -> ProjectOut:
    """Create a project in the organisation."""
    service = ProjectService(ctx)
    project = await service.create(org_id, body.name, body.slug)
    _, perms = await service.get(project.id)
    return ProjectOut.of(project, perms)


@router.get("/projects/{project_id}", summary="Get a project")
async def get_project(project_id: uuid.UUID, ctx: Context) -> ProjectOut:
    """Return a project with the caller's permissions in ``my_permissions``."""
    project, perms = await ProjectService(ctx).get(project_id)
    return ProjectOut.of(project, perms)


@router.patch("/projects/{project_id}", summary="Update a project")
async def update_project(project_id: uuid.UUID, body: ProjectUpdateIn, ctx: Context) -> ProjectOut:
    """Rename the project or change its settings."""
    service = ProjectService(ctx)
    project = await service.update(project_id, name=body.name, settings=body.settings)
    perms = await ctx.authorizer.project_permissions(ctx.principal, project_id)
    return ProjectOut.of(project, perms)


@router.delete("/projects/{project_id}", status_code=204, summary="Delete a project")
async def delete_project(project_id: uuid.UUID, ctx: Context) -> Response:
    """Delete the project and everything in it."""
    await ProjectService(ctx).delete(project_id)
    return Response(status_code=204)


@router.get("/projects/{project_id}/grants", summary="List access grants")
async def list_grants(project_id: uuid.UUID, ctx: Context) -> list[GrantOut]:
    """Return who holds which role on the project."""
    return [GrantOut.of(g) for g in await ProjectService(ctx).list_grants(project_id)]


@router.put("/projects/{project_id}/grants", summary="Replace access grants")
async def replace_grants(
    project_id: uuid.UUID,
    body: Annotated[list[GrantIn], Body(max_length=500)],
    ctx: Context,
) -> list[GrantOut]:
    """Replace the full list of grants. Sending the same list again changes nothing."""
    specs = [GrantSpec(g.subject_type, g.subject_id, g.role) for g in body]
    return [GrantOut.of(g) for g in await ProjectService(ctx).replace_grants(project_id, specs)]


@router.delete(
    "/projects/{project_id}/grants/{grant_id}", status_code=204, summary="Remove a grant"
)
async def delete_grant(project_id: uuid.UUID, grant_id: uuid.UUID, ctx: Context) -> Response:
    """Remove one grant."""
    await ProjectService(ctx).delete_grant(project_id, grant_id)
    return Response(status_code=204)
