"""An organisation with one actor per role, and a second organisation, for endpoint tests."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import FastAPI

from server_support.actors import Actor, make_actor, services
from stackweight_server.db.models import Organisation, Project
from stackweight_server.rbac.permissions import OrgRole, ProjectRole, SubjectType
from stackweight_server.repositories.orgs import OrgRepository
from stackweight_server.repositories.projects import GrantRepository, GrantSpec, ProjectRepository


@dataclass
class World:
    """Actors by role in ``org``; ``other_admin`` administers ``other_org`` only."""

    org: Organisation
    other_org: Organisation
    owner: Actor
    admin: Actor
    member: Actor
    other_admin: Actor
    stranger: Actor

    def actor(self, name: str) -> Actor | None:
        """Return the actor with this attribute name, or ``None`` for ``anonymous``."""
        if name == "anonymous":
            return None
        found: Actor = getattr(self, name)
        return found


async def build_world(app: FastAPI, settings: dict[str, object] | None = None) -> World:
    """Create both organisations and every actor."""
    actors = {
        name: await make_actor(app, f"{name}@example.com")
        for name in ("owner", "admin", "member", "other_admin", "stranger")
    }
    async with services(app).sessionmaker() as db:
        orgs = OrgRepository(db)
        org = await orgs.add("Acme", "acme", settings or {})
        other = await orgs.add("Other", "other")
        await orgs.add_member(org.id, actors["owner"].id, OrgRole.OWNER)
        await orgs.add_member(org.id, actors["admin"].id, OrgRole.ADMIN)
        await orgs.add_member(org.id, actors["member"].id, OrgRole.MEMBER)
        await orgs.add_member(other.id, actors["other_admin"].id, OrgRole.OWNER)
        await db.commit()
    return World(org=org, other_org=other, **actors)


@dataclass
class ProjectWorld(World):
    """``World`` plus a project with a maintainer, an editor and a viewer (all org members)."""

    project: Project | None = None
    maintainer: Actor | None = None
    editor: Actor | None = None
    viewer: Actor | None = None


async def build_project_world(
    app: FastAPI, settings: dict[str, object] | None = None
) -> ProjectWorld:
    """Create the organisations, a project and one actor per project role."""
    base = await build_world(app, settings)
    people = {
        role: await make_actor(app, f"{role.value}@example.com")
        for role in (ProjectRole.MAINTAINER, ProjectRole.EDITOR, ProjectRole.VIEWER)
    }
    async with services(app).sessionmaker() as db:
        orgs = OrgRepository(db)
        project = await ProjectRepository(db).add(base.org.id, "Api", "api")
        specs = []
        for role, actor in people.items():
            await orgs.add_member(base.org.id, actor.id, OrgRole.MEMBER)
            specs.append(GrantSpec(SubjectType.USER, actor.id, role))
        await GrantRepository(db).replace(project.id, specs)
        await db.commit()
    return ProjectWorld(
        **vars(base),
        project=project,
        maintainer=people[ProjectRole.MAINTAINER],
        editor=people[ProjectRole.EDITOR],
        viewer=people[ProjectRole.VIEWER],
    )
