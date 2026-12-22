"""Invitations: an admin creates them; the invitee accepts through the link."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Path, Request, Response
from pydantic import BaseModel, Field

from stackweight_server.api.v1.auth import SessionOut, start_session
from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.schemas import Email, StrictModel
from stackweight_server.auth.deps import DbSession, OptionalAuth, Services, client_host
from stackweight_server.auth.passwords import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH
from stackweight_server.auth.principal import Principal
from stackweight_server.db.models import Invite, User
from stackweight_server.problems import (
    ConflictProblem,
    ForbiddenProblem,
    TooManyRequestsProblem,
    UnprocessableProblem,
)
from stackweight_server.rbac.permissions import OrgRole
from stackweight_server.repositories.users import UserRepository
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.invites import InviteService, accept_invite, find_open_invite

router = APIRouter(tags=["invitations"])

_ACCEPTS_PER_WINDOW = 20


class InviteIn(StrictModel):
    """Who to invite and with which role."""

    email: Email
    role: OrgRole = OrgRole.MEMBER


class InviteOut(BaseModel):
    """A pending invitation. The token is never shown again."""

    id: uuid.UUID
    email: str
    role: OrgRole
    expires_at: datetime
    expired: bool
    """The link no longer works; ``POST .../resend`` renews it."""
    created_at: datetime
    created_by: uuid.UUID | None

    @classmethod
    def of(cls, invite: Invite) -> InviteOut:
        """Build from a row."""
        return cls(
            id=invite.id,
            email=invite.email,
            role=invite.role,
            expires_at=invite.expires_at,
            expired=invite.expires_at <= datetime.now(UTC),
            created_at=invite.created_at,
            created_by=invite.created_by,
        )


class InviteCreatedOut(BaseModel):
    """A new invitation; ``link`` is set only when no email was sent."""

    invite: InviteOut
    link: str | None
    emailed: bool


class AcceptIn(StrictModel):
    """For someone without an account: the password and name for the new account."""

    password: (
        Annotated[str, Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)] | None
    ) = None
    display_name: Annotated[str, Field(min_length=1, max_length=200)] | None = None


class AcceptOut(BaseModel):
    """The organisation joined, and the new session when an account was created."""

    org_id: uuid.UUID
    role: OrgRole
    session: SessionOut | None = None


InviteToken = Annotated[str, Path(min_length=16, max_length=128)]


@router.get("/orgs/{org_id}/invites", summary="List pending invitations")
async def list_invites(org_id: uuid.UUID, ctx: Context) -> list[InviteOut]:
    """Return invitations not yet accepted."""
    return [InviteOut.of(i) for i in await InviteService(ctx).list_pending(org_id)]


@router.post("/orgs/{org_id}/invites", status_code=201, summary="Invite someone")
async def create_invite(org_id: uuid.UUID, body: InviteIn, ctx: Context) -> InviteCreatedOut:
    """Create a single-use link valid for 7 days, emailed when SMTP is configured."""
    created = await InviteService(ctx).create(org_id, body.email, body.role)
    return InviteCreatedOut(
        invite=InviteOut.of(created.invite), link=created.link, emailed=created.emailed
    )


@router.post(
    "/orgs/{org_id}/invites/{invite_id}/resend",
    summary="Send an invitation again",
    responses={404: {"description": "No pending invitation has that id"}},
)
async def resend_invite(org_id: uuid.UUID, invite_id: uuid.UUID, ctx: Context) -> InviteCreatedOut:
    """Replace the link with a new one valid 7 days and email it when mail is configured.

    The old link stops working. ``link`` is set only when no email was sent.
    """
    created = await InviteService(ctx).resend(org_id, invite_id)
    return InviteCreatedOut(
        invite=InviteOut.of(created.invite), link=created.link, emailed=created.emailed
    )


@router.delete(
    "/orgs/{org_id}/invites/{invite_id}", status_code=204, summary="Withdraw an invitation"
)
async def delete_invite(org_id: uuid.UUID, invite_id: uuid.UUID, ctx: Context) -> Response:
    """Delete a pending invitation so its link stops working."""
    await InviteService(ctx).withdraw(org_id, invite_id)
    return Response(status_code=204)


@router.post(
    "/invites/{token}/accept",
    summary="Accept an invitation",
    responses={404: {"description": "Unknown, used or expired invitation"}},
)
async def accept(
    token: InviteToken,
    request: Request,
    response: Response,
    services: Services,
    db: DbSession,
    auth: OptionalAuth,
    body: AcceptIn | None = None,
) -> AcceptOut:
    """Join the organisation.

    A signed-in user whose email matches the invitation joins at once. Someone without an
    account sends a password, and an account is created for the invited email.
    """
    key = f"invite-accept:{client_host(request)}"
    window = services.settings.login_window_seconds
    if not await services.rate_limiter.hit(key, _ACCEPTS_PER_WINDOW, window):
        raise TooManyRequestsProblem(
            "Too many attempts. Wait and try again.",
            headers={"Retry-After": str(await services.rate_limiter.retry_after(key))},
        )
    if auth is not None and auth.user is None:
        raise ForbiddenProblem("Agent keys cannot accept invitations.")
    probe = ServiceContext(
        principal=auth.principal if auth else Principal(kind="user"),
        db=db,
        services=services,
        request=request,
    )
    invite = await find_open_invite(probe, token)
    session: SessionOut | None = None
    if auth is not None and auth.user is not None:
        user: User = auth.user
        await accept_invite(probe, invite, user)
        await db.commit()
    else:
        user = await _create_invited_user(db, services, invite, body)
        ctx = ServiceContext(
            principal=Principal.for_user(user.id, is_superadmin=False),
            db=db,
            services=services,
            request=request,
        )
        await accept_invite(ctx, invite, user)
        await db.commit()
        session = await start_session(services, request, response, user)
    return AcceptOut(org_id=invite.org_id, role=invite.role, session=session)


async def _create_invited_user(
    db: DbSession, services: Services, invite: Invite, body: AcceptIn | None
) -> User:
    users = UserRepository(db)
    if await users.get_by_email(invite.email) is not None:
        raise ConflictProblem(
            "An account with this email exists. Sign in, then open the link again.",
            extra={"code": "sign_in_to_accept"},
        )
    if body is None or body.password is None:
        raise UnprocessableProblem(
            "Choose a password to create your account.", extra={"code": "password_required"}
        )
    return await users.add(
        invite.email,
        password_hash=services.passwords.hash(body.password),
        display_name=body.display_name,
    )
