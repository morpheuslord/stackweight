"""An organisation with one actor per role, and a second organisation, for endpoint tests."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import FastAPI

from server_support.actors import Actor, make_actor, services
from stackweight_server.db.models import Organisation
from stackweight_server.rbac.permissions import OrgRole
from stackweight_server.repositories.orgs import OrgRepository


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
