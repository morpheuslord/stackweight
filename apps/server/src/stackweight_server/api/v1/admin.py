"""Instance administration for superadmins: users and organisations."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, Field

from stackweight_server.api.v1.agent_keys import AgentKeyCreatedOut, AgentKeyOut
from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.orgs import AuditAction, AuditEventOut
from stackweight_server.api.v1.schemas import Email, Name, StrictModel
from stackweight_server.auth.agent_keys import DEFAULT_EXPIRY_DAYS, MAX_EXPIRY_DAYS
from stackweight_server.db.models import User
from stackweight_server.repositories.admin import OrgCounts
from stackweight_server.repositories.audit import AuditFilter
from stackweight_server.services.admin import AdminService
from stackweight_server.settings import MailProvider, SmtpSecurity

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


class MailStatusOut(BaseModel):
    """How the server sends mail. Credentials are never shown."""

    provider: MailProvider
    """``none``, ``smtp``, ``gmail`` or ``resend``."""
    enabled: bool
    """Whether mail leaves the server. Invitations, password resets and tests need it."""
    sender: str | None
    """The From address."""
    smtp_host: str | None
    smtp_port: int | None
    smtp_security: SmtpSecurity | None
    password_reset: bool
    """Whether people can reset a forgotten password by email."""


class MailTestIn(StrictModel):
    """Where to send the test message. The caller's own address when left out."""

    to: Email | None = None


class MailTestOut(BaseModel):
    """The outcome of a test message."""

    sent: bool
    provider: MailProvider
    to: str
    error: str | None
    """Why the provider did not accept the message. Safe to show; holds no credentials."""


@router.get("/mail", summary="Read the mail settings")
async def mail_status(ctx: Context) -> MailStatusOut:
    """Return the mail provider and sender, without credentials.

    Needs ``instance.settings.update``.
    """
    AdminService(ctx).mail_status()
    settings = ctx.services.settings
    mailer = ctx.services.mailer
    smtp = mailer.provider in ("smtp", "gmail")
    return MailStatusOut(
        provider=mailer.provider,
        enabled=mailer.enabled,
        sender=settings.mail_sender if mailer.enabled else None,
        smtp_host=settings.smtp_host_effective if smtp else None,
        smtp_port=settings.smtp_port_effective if smtp else None,
        smtp_security=settings.smtp_security_effective if smtp else None,
        password_reset=mailer.enabled,
    )


@router.post(
    "/mail/test",
    summary="Send a test email",
    responses={429: {"description": "Too many test messages"}},
)
async def mail_test(body: MailTestIn, ctx: Context) -> MailTestOut:
    """Send a test message through the configured provider and report what happened.

    A provider failure is not an HTTP error: ``sent`` is false and ``error`` says why.
    Needs ``instance.settings.update``.
    """
    to, error = await AdminService(ctx).send_test_mail(body.to)
    return MailTestOut(
        sent=error is None, provider=ctx.services.mailer.provider, to=to, error=error
    )


class ScannerKeyIn(StrictModel):
    """A new scanner key's name and lifetime in days."""

    name: Name
    expires_in_days: Annotated[int, Field(ge=1, le=MAX_EXPIRY_DAYS)] = DEFAULT_EXPIRY_DAYS


@router.get("/scanner-keys", summary="List the scanner keys for every project")
async def scanner_keys(ctx: Context) -> list[AgentKeyOut]:
    """Return the keys without their secrets. Needs ``instance.settings.update``."""
    return [AgentKeyOut.of(k) for k in await AdminService(ctx).scanner_keys()]


@router.post("/scanner-keys", status_code=201, summary="Create a scanner key for every project")
async def create_scanner_key(body: ScannerKeyIn, ctx: Context) -> AgentKeyCreatedOut:
    """Create a key for the scanner container. The plaintext is in this response only.

    A scanner with it reads the cloud of every project that has its sign-in in the web app, with
    that sign-in and nothing else. Needs ``instance.settings.update``.
    """
    token, key = await AdminService(ctx).create_scanner_key(body.name, body.expires_in_days)
    return AgentKeyCreatedOut(key=AgentKeyOut.of(key), token=token)


@router.delete(
    "/scanner-keys/{key_id}", status_code=204, summary="Revoke a scanner key for every project"
)
async def revoke_scanner_key(key_id: uuid.UUID, ctx: Context) -> Response:
    """Revoke a key; a scanner with it gets no more work. Needs ``instance.settings.update``."""
    await AdminService(ctx).revoke_scanner_key(key_id)
    return Response(status_code=204)


@router.get("/audit", summary="Read the instance audit log")
async def instance_audit(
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
    """Return events that belong to no organisation, newest first.

    These are instance administration, password resets and mail tests. Filters and paging
    work as in an organisation's audit log. Needs ``instance.settings.update``.
    """
    where = AuditFilter(
        org_id=None,
        actor_id=actor_id,
        action=action,
        action_prefix=action_prefix,
        target_type=target_type,
        target_id=target_id,
        after=after,
        before=before,
        before_id=before_id,
    )
    events, actors = await AdminService(ctx).audit_log(where, limit=limit)
    return [AuditEventOut.of(e, actors.get(e.actor_id) if e.actor_id else None) for e in events]
