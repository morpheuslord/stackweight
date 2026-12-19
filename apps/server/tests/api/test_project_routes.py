"""Standard checks for every project, grant and agent key endpoint."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.world import ProjectWorld, build_project_world
from sqlalchemy import select

from stackweight_server.db.models import AuditEvent
from stackweight_server.repositories.projects import AgentKeyRepository, GrantRepository


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    minimum: str
    status: int
    below: str | None = None
    body: Any = None
    audit: str | None = None

    @property
    def id(self) -> str:
        return f"{self.method} {self.path}"


ROUTES = [
    Route("GET", "/orgs/{org}/projects", "member", 200),
    Route(
        "POST",
        "/orgs/{org}/projects",
        "admin",
        201,
        "member",
        {"name": "New", "slug": "new"},
        "project.created",
    ),
    Route("GET", "/projects/{project}", "viewer", 200, None),
    Route(
        "PATCH",
        "/projects/{project}",
        "maintainer",
        200,
        "editor",
        {"name": "x"},
        "project.updated",
    ),
    Route("DELETE", "/projects/{project}", "maintainer", 204, "editor", None, "project.deleted"),
    Route("GET", "/projects/{project}/grants", "viewer", 200),
    Route(
        "PUT",
        "/projects/{project}/grants",
        "maintainer",
        200,
        "editor",
        [],
        "project.grants.replaced",
    ),
    Route(
        "DELETE",
        "/projects/{project}/grants/{grant}",
        "maintainer",
        204,
        "editor",
        None,
        "project.grant.removed",
    ),
    Route("GET", "/projects/{project}/agent-keys", "maintainer", 200, "editor"),
    Route(
        "POST",
        "/projects/{project}/agent-keys",
        "maintainer",
        201,
        "editor",
        {"name": "ci"},
        "agent_key.created",
    ),
    Route(
        "DELETE",
        "/projects/{project}/agent-keys/{key}",
        "maintainer",
        204,
        "editor",
        None,
        "agent_key.revoked",
    ),
]


async def _prepare(app: FastAPI) -> tuple[ProjectWorld, dict[str, str]]:
    world = await build_project_world(app)
    assert world.project is not None and world.viewer is not None
    async with services(app).sessionmaker() as db:
        grants = await GrantRepository(db).list_for_project(world.project.id)
        viewer_grant = next(g for g in grants if g.subject_id == world.viewer.id)
        key = await AgentKeyRepository(db).add(
            world.project.id,
            "existing",
            "swk_00000000_AAAAAAAA",
            "0" * 64,
            datetime.now(UTC) + timedelta(days=30),
            None,
        )
        await db.commit()
    return world, {
        "org": str(world.org.id),
        "project": str(world.project.id),
        "grant": str(viewer_grant.id),
        "key": str(key.id),
    }


async def _call(app: FastAPI, world: ProjectWorld, route: Route, values: dict[str, str], who: str):  # type: ignore[no-untyped-def]
    async with client_for(app, world.actor(who)) as http:
        return await http.request(
            route.method, "/api/v1" + route.path.format(**values), json=route.body
        )


@pytest.mark.parametrize("route", ROUTES, ids=lambda r: r.id)
async def test_unauthenticated_401(app: FastAPI, route: Route) -> None:
    world, values = await _prepare(app)
    assert (await _call(app, world, route, values, "anonymous")).status_code == 401


@pytest.mark.parametrize("route", ROUTES, ids=lambda r: r.id)
async def test_other_org_404(app: FastAPI, route: Route) -> None:
    world, values = await _prepare(app)
    response = await _call(app, world, route, values, "other_admin")
    assert response.status_code == 404, response.text


@pytest.mark.parametrize("route", ROUTES, ids=lambda r: r.id)
async def test_minimum_permission_succeeds(app: FastAPI, route: Route) -> None:
    world, values = await _prepare(app)
    if route.below is not None:
        refused = await _call(app, world, route, values, route.below)
        assert refused.status_code == 403, refused.text
    response = await _call(app, world, route, values, route.minimum)
    assert response.status_code == route.status, response.text


@pytest.mark.parametrize("route", [r for r in ROUTES if r.audit], ids=lambda r: r.id)
async def test_every_mutation_writes_audit_event(app: FastAPI, route: Route) -> None:
    world, values = await _prepare(app)
    actor = world.actor(route.minimum)
    assert actor is not None
    response = await _call(app, world, route, values, route.minimum)
    assert response.status_code == route.status, response.text
    async with services(app).sessionmaker() as db:
        events = (
            (await db.execute(select(AuditEvent).where(AuditEvent.action == route.audit)))
            .scalars()
            .all()
        )
    assert len(events) == 1
    assert events[0].org_id == world.org.id and events[0].actor_id == actor.id
