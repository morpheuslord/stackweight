"""Standard checks for every organisation, invitation, team and audit endpoint."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from server_support.actors import client_for, make_user, services
from server_support.world import World, build_world
from sqlalchemy import select

from stackweight_server.auth.tokens import hash_token
from stackweight_server.db.models import AuditEvent
from stackweight_server.rbac.permissions import OrgRole
from stackweight_server.repositories.orgs import InviteRepository, TeamRepository


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    minimum: str
    status: int
    below: str | None = None
    body: dict[str, Any] | None = None
    audit: str | None = None

    @property
    def id(self) -> str:
        return f"{self.method} {self.path}"


ROUTES = [
    Route("GET", "/orgs/{org}", "member", 200),
    Route("PATCH", "/orgs/{org}", "admin", 200, "member", {"name": "Renamed"}, "org.updated"),
    Route("DELETE", "/orgs/{org}", "owner", 204, "admin", None, "org.deleted"),
    Route("GET", "/orgs/{org}/members", "member", 200),
    Route(
        "POST",
        "/orgs/{org}/members",
        "admin",
        201,
        "member",
        {"email": "newbie@example.com"},
        "org.member.added",
    ),
    Route(
        "PATCH",
        "/orgs/{org}/members/{member}",
        "admin",
        200,
        "member",
        {"role": "admin"},
        "org.member.role_changed",
    ),
    Route(
        "DELETE", "/orgs/{org}/members/{member}", "admin", 204, "member", None, "org.member.removed"
    ),
    Route("GET", "/orgs/{org}/invites", "admin", 200, "member"),
    Route(
        "POST",
        "/orgs/{org}/invites",
        "admin",
        201,
        "member",
        {"email": "x@example.com"},
        "invite.created",
    ),
    Route("DELETE", "/orgs/{org}/invites/{invite}", "admin", 204, "member", None, "invite.deleted"),
    Route("GET", "/orgs/{org}/teams", "member", 200),
    Route("POST", "/orgs/{org}/teams", "admin", 201, "member", {"name": "new"}, "team.created"),
    Route("PATCH", "/teams/{team}", "admin", 200, "member", {"name": "renamed"}, "team.updated"),
    Route("DELETE", "/teams/{team}", "admin", 204, "member", None, "team.deleted"),
    Route(
        "PUT", "/teams/{team}/members/{member}", "admin", 200, "member", None, "team.member.added"
    ),
    Route(
        "DELETE",
        "/teams/{team}/members/{teammate}",
        "admin",
        204,
        "member",
        None,
        "team.member.removed",
    ),
    Route("GET", "/orgs/{org}/audit", "admin", 200, "member"),
]


async def _prepare(app: FastAPI) -> tuple[World, dict[str, str]]:
    world = await build_world(app)
    await make_user(app, "newbie@example.com")
    async with services(app).sessionmaker() as db:
        team = await TeamRepository(db).add(world.org.id, "ops")
        await TeamRepository(db).add_member(team.id, world.admin.id)
        invite = await InviteRepository(db).add(
            world.org.id,
            "pending@example.com",
            OrgRole.MEMBER,
            hash_token("pending-invite-token"),
            datetime.now(UTC) + timedelta(days=7),
            world.admin.id,
        )
        await db.commit()
    values = {
        "org": str(world.org.id),
        "team": str(team.id),
        "invite": str(invite.id),
        "member": str(world.member.id),
        "teammate": str(world.admin.id),
    }
    return world, values


async def _call(app: FastAPI, world: World, route: Route, values: dict[str, str], who: str):  # type: ignore[no-untyped-def]
    async with client_for(app, world.actor(who)) as http:
        return await http.request(
            route.method, "/api/v1" + route.path.format(**values), json=route.body
        )


@pytest.mark.parametrize("route", ROUTES, ids=lambda r: r.id)
async def test_unauthenticated_401(app: FastAPI, route: Route) -> None:
    world, values = await _prepare(app)
    response = await _call(app, world, route, values, "anonymous")
    assert response.status_code == 401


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
    [event] = events
    assert event.org_id == world.org.id
    assert event.actor_id == actor.id
    assert event.ip == "127.0.0.1"
