"""Organisations, members and the audit log."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel

from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.schemas import Email, Name, Slug, StrictModel
from stackweight_server.db.models import AuditEvent, Organisation, OrgMember, User
from stackweight_server.org_settings import OrgSettings
from stackweight_server.rbac.permissions import OrgRole, Permission
from stackweight_server.repositories.audit import AuditFilter
from stackweight_server.services.orgs import OrgService

router = APIRouter(tags=["organisations"])


class OrgCreateIn(StrictModel):
    """A new organisation."""

    name: Name
    slug: Slug


class OrgUpdateIn(StrictModel):
    """Changes to an organisation. Settings not listed keep their value."""

    name: Name | None = None
    settings: dict[str, Any] | None = None


class OrgSummaryOut(BaseModel):
    """An organisation in a list, with the caller's role."""

    id: uuid.UUID
    name: str
    slug: str
    role: OrgRole


class OrgOut(BaseModel):
    """One organisation, its settings and what the caller may do in it."""

    id: uuid.UUID
    name: str
    slug: str
    settings: OrgSettings
    created_at: datetime
    my_permissions: list[Permission]

    @classmethod
    def of(cls, org: Organisation, perms: frozenset[Permission]) -> OrgOut:
        """Build from a row and the caller's permissions."""
        return cls(
            id=org.id,
            name=org.name,
            slug=org.slug,
            settings=OrgSettings.of(org.settings),
            created_at=org.created_at,
            my_permissions=sorted(perms),
        )


class MemberIn(StrictModel):
    """An existing user to add, and their role."""

    email: Email
    role: OrgRole = OrgRole.MEMBER


class RoleIn(StrictModel):
    """A new organisation role."""

    role: OrgRole


class MemberOut(BaseModel):
    """A member of an organisation."""

    user_id: uuid.UUID
    email: str
    display_name: str | None
    role: OrgRole
    joined_at: datetime

    @classmethod
    def of(cls, member: OrgMember, user: User) -> MemberOut:
        """Build from the membership and user rows."""
        return cls(
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
            role=member.role,
            joined_at=member.created_at,
        )


class AuditEventOut(BaseModel):
    """One audit log entry."""

    id: uuid.UUID
    at: datetime
    actor_type: str
    actor_id: uuid.UUID | None
    actor_email: str | None = None
    """The email of the acting user, or of the person a personal key acted for, while the
    account exists."""
    actor_name: str | None = None
    """Their display name, when they set one."""
    action: str
    target_type: str
    target_id: uuid.UUID | None
    data: dict[str, Any]
    ip: str | None
    user_agent: str | None

    @classmethod
    def of(cls, event: AuditEvent, actor: User | None = None) -> AuditEventOut:
        """Build from a row and, for a user's event, that user."""
        return cls(
            id=event.id,
            at=event.at,
            actor_type=event.actor_type.value,
            actor_id=event.actor_id,
            actor_email=actor.email if actor else None,
            actor_name=actor.display_name if actor else None,
            action=event.action,
            target_type=event.target_type,
            target_id=event.target_id,
            data=event.data,
            ip=event.ip,
            user_agent=event.user_agent,
        )


@router.get("/orgs", summary="List my organisations")
async def list_orgs(ctx: Context) -> list[OrgSummaryOut]:
    """Return the organisations the caller belongs to."""
    rows = await OrgService(ctx).list_mine()
    return [OrgSummaryOut(id=o.id, name=o.name, slug=o.slug, role=r) for o, r in rows]


@router.post("/orgs", status_code=201, summary="Create an organisation")
async def create_org(body: OrgCreateIn, ctx: Context) -> OrgOut:
    """Create an organisation; the caller becomes its owner."""
    service = OrgService(ctx)
    org = await service.create(body.name, body.slug)
    _, perms = await service.get(org.id)
    return OrgOut.of(org, perms)


@router.get("/orgs/{org_id}", summary="Get an organisation")
async def get_org(org_id: uuid.UUID, ctx: Context) -> OrgOut:
    """Return an organisation with the caller's permissions in ``my_permissions``."""
    org, perms = await OrgService(ctx).get(org_id)
    return OrgOut.of(org, perms)


@router.patch("/orgs/{org_id}", summary="Update an organisation")
async def update_org(org_id: uuid.UUID, body: OrgUpdateIn, ctx: Context) -> OrgOut:
    """Rename the organisation or change its settings."""
    service = OrgService(ctx)
    org = await service.update(org_id, name=body.name, settings=body.settings)
    return OrgOut.of(org, await ctx.authorizer.org_permissions(ctx.principal, org_id))


@router.delete("/orgs/{org_id}", status_code=204, summary="Delete an organisation")
async def delete_org(org_id: uuid.UUID, ctx: Context) -> Response:
    """Delete the organisation with its projects, scans and teams."""
    await OrgService(ctx).delete(org_id)
    return Response(status_code=204)


@router.get("/orgs/{org_id}/members", summary="List members")
async def list_members(org_id: uuid.UUID, ctx: Context) -> list[MemberOut]:
    """Return the organisation's members."""
    return [MemberOut.of(m, u) for m, u in await OrgService(ctx).members(org_id)]


@router.post("/orgs/{org_id}/members", status_code=201, summary="Add a member")
async def add_member(org_id: uuid.UUID, body: MemberIn, ctx: Context) -> MemberOut:
    """Add a user who already has an account. Use an invitation for anyone else."""
    member, user = await OrgService(ctx).add_member(org_id, body.email, body.role)
    return MemberOut.of(member, user)


@router.patch("/orgs/{org_id}/members/{user_id}", summary="Change a member's role")
async def change_member_role(
    org_id: uuid.UUID, user_id: uuid.UUID, body: RoleIn, ctx: Context
) -> MemberOut:
    """Change a member's role. The last owner cannot be demoted."""
    member, user = await OrgService(ctx).change_role(org_id, user_id, body.role)
    return MemberOut.of(member, user)


@router.delete("/orgs/{org_id}/members/{user_id}", status_code=204, summary="Remove a member")
async def remove_member(org_id: uuid.UUID, user_id: uuid.UUID, ctx: Context) -> Response:
    """Remove a member. The last owner cannot be removed."""
    await OrgService(ctx).remove_member(org_id, user_id)
    return Response(status_code=204)


AuditAction = Annotated[str | None, Query(max_length=128)]


@router.get("/orgs/{org_id}/audit", summary="Read the audit log")
async def audit_log(
    org_id: uuid.UUID,
    ctx: Context,
    actor_id: uuid.UUID | None = None,
    action: AuditAction = None,
    action_prefix: AuditAction = None,
    target_type: Annotated[str | None, Query(max_length=64)] = None,
    target_id: uuid.UUID | None = None,
    after: datetime | None = None,
    before: datetime | None = None,
    before_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AuditEventOut]:
    """Return audit events, newest first, filtered by actor, action, target and time.

    ``action_prefix`` matches a family such as ``invite.``, or several with commas between them.
    What a personal key did names its person. ``after`` and ``before`` bound
    the time. For the next page, pass the last event's ``at`` as ``before`` and its ``id``
    as ``before_id``.
    """
    where = AuditFilter(
        org_id=org_id,
        actor_id=actor_id,
        action=action,
        action_prefix=action_prefix,
        target_type=target_type,
        target_id=target_id,
        after=after,
        before=before,
        before_id=before_id,
    )
    events, actors = await OrgService(ctx).audit_log(where, limit=limit)
    return [AuditEventOut.of(e, actors.get(e.actor_id) if e.actor_id else None) for e in events]


@router.get("/orgs/{org_id}/audit/actions", summary="List the actions in the audit log")
async def audit_actions(org_id: uuid.UUID, ctx: Context) -> list[str]:
    """Return every action name recorded for the organisation, for a filter menu."""
    return await OrgService(ctx).audit_actions(org_id)
