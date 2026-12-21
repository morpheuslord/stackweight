"""Instance administration for superadmins: users and organisations."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel

from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.schemas import StrictModel
from stackweight_server.db.models import User
from stackweight_server.repositories.admin import OrgCounts
from stackweight_server.services.admin import AdminService

router = APIRouter(prefix="/admin", tags=["admin"])


class InstanceUserOut(BaseModel):
    """A user as an instance administrator sees them."""

    id: uuid.UUID
    email: str
    display_name: str | None
    is_superadmin: bool
    totp_enabled: bool
    disabled: bool
    disabled_at: datetime | None
    created_at: datetime
    orgs: list[str]
    """Slugs of the organisations the user belongs to."""

    @classmethod
    def of(cls, user: User, orgs: list[str]) -> InstanceUserOut:
        """Build from a user row and their organisation slugs."""
        return cls(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            is_superadmin=user.is_superadmin,
            totp_enabled=user.totp_enabled,
            disabled=user.disabled_at is not None,
            disabled_at=user.disabled_at,
            created_at=user.created_at,
            orgs=orgs,
        )


class InstanceUserUpdateIn(StrictModel):
    """Changes to a user. Fields left out keep their value."""

    disabled: bool | None = None
    is_superadmin: bool | None = None


class InstanceOrgOut(BaseModel):
    """An organisation as an instance administrator sees it."""

    id: uuid.UUID
    name: str
    slug: str
    created_at: datetime
    member_count: int
    project_count: int

    @classmethod
    def of(cls, row: OrgCounts) -> InstanceOrgOut:
        """Build from an organisation and its counts."""
        return cls(
            id=row.org.id,
            name=row.org.name,
            slug=row.org.slug,
            created_at=row.org.created_at,
            member_count=row.member_count,
            project_count=row.project_count,
        )


@router.get("/users", summary="List every user on the instance")
async def list_users(ctx: Context) -> list[InstanceUserOut]:
    """Return every account, by email, with its organisations. Needs ``instance.users.manage``."""
    return [InstanceUserOut.of(u, orgs) for u, orgs in await AdminService(ctx).list_users()]


@router.patch(
    "/users/{user_id}",
    summary="Disable, enable or change a user's instance role",
    responses={409: {"description": "It would leave no superadmin, or disables yourself"}},
)
async def update_user(
    user_id: uuid.UUID, body: InstanceUserUpdateIn, ctx: Context
) -> InstanceUserOut:
    """Disable or enable an account, or grant or revoke instance administration.

    Disabling ends the user's sessions. The last enabled superadmin cannot be disabled or
    demoted (409 ``last_superadmin``), and nobody can disable themselves (409
    ``cannot_disable_self``). Needs ``instance.users.manage``.
    """
    user, orgs = await AdminService(ctx).update_user(
        user_id, disabled=body.disabled, is_superadmin=body.is_superadmin
    )
    return InstanceUserOut.of(user, orgs)


@router.get("/orgs", summary="List every organisation on the instance")
async def list_orgs(ctx: Context) -> list[InstanceOrgOut]:
    """Return every organisation with member and project counts.

    Needs ``instance.settings.update``.
    """
    return [InstanceOrgOut.of(row) for row in await AdminService(ctx).list_orgs()]
