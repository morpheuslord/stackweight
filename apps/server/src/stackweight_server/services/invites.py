"""Invitations: create, list, withdraw and accept."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from stackweight_server.auth.tokens import hash_token, new_token
from stackweight_server.db.models import Invite, Organisation, User
from stackweight_server.problems import ConflictProblem, ForbiddenProblem, NotFoundProblem
from stackweight_server.rbac.permissions import OrgRole, Permission
from stackweight_server.repositories.orgs import InviteRepository, OrgRepository
from stackweight_server.services.context import ServiceContext

#: How long an invitation link works.
INVITE_VALID_DAYS = 7
_INVALID = "This invitation is not valid. It may have been used, withdrawn or expired."


@dataclass(frozen=True, slots=True)
class CreatedInvite:
    """A new invitation and how it reaches the invitee.

    Attributes:
        invite: The stored invitation.
        link: The acceptance link. Returned only when no email was sent, so an admin can pass
            it on; it is never stored.
        emailed: Whether the link was emailed.
    """

    invite: Invite
    link: str | None
    emailed: bool


def invite_link(base_url: str, token: str) -> str:
    """Return the web app address where an invitation is accepted."""
    return f"{base_url.rstrip('/')}/invite/{token}"


class InviteService:
    """Invitation endpoints.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and its repositories."""
        self.ctx = ctx
        self.invites = InviteRepository(ctx.db)
        self.orgs = OrgRepository(ctx.db)

    async def list_pending(self, org_id: uuid.UUID) -> list[Invite]:
        """Return invitations not yet accepted."""
        await self._require(org_id, Permission.ORG_MEMBERS_MANAGE)
        return await self.invites.list_pending(org_id)

    async def create(self, org_id: uuid.UUID, email: str, role: OrgRole) -> CreatedInvite:
        """Create a single-use invitation valid for seven days and email it when SMTP is set.

        Raises:
            ForbiddenProblem: Inviting an owner without ``org.owners.manage``.
            ConflictProblem: The person is already a member.
        """
        await self._require(org_id, Permission.ORG_MEMBERS_MANAGE)
        if role is OrgRole.OWNER:
            await self._require(org_id, Permission.ORG_OWNERS_MANAGE)
        org = await self.orgs.get(org_id)
        if org is None:  # pragma: no cover - require_org already refused
            raise NotFoundProblem("The organisation does not exist or you cannot see it.")
        for _member, user in await self.orgs.list_members_with_users(org_id):
            if user.email.lower() == email.lower():
                raise ConflictProblem("That person is already a member.")
        token = new_token()
        invite = await self.invites.add(
            org_id,
            email,
            role,
            hash_token(token),
            datetime.now(UTC) + timedelta(days=INVITE_VALID_DAYS),
            self.ctx.user_id,
        )
        await self.ctx.audit(
            "invite.created",
            "invite",
            invite.id,
            org_id=org_id,
            data={"email": email, "role": role.value},
        )
        await self.ctx.commit()
        link = invite_link(str(self.ctx.services.settings.public_base_url), token)
        emailed = await self._send(org, email, link)
        return CreatedInvite(invite=invite, link=None if emailed else link, emailed=emailed)

    async def resend(self, org_id: uuid.UUID, invite_id: uuid.UUID) -> CreatedInvite:
        """Give a pending invitation a new link, valid seven days from now, and send it again.

        The old link stops working. Works on expired invitations too, so a lapsed one can be
        renewed without inviting the person again.

        Raises:
            NotFoundProblem: No pending invitation of this organisation has that id.
        """
        await self._require(org_id, Permission.ORG_MEMBERS_MANAGE)
        invite = await self.invites.get(invite_id)
        if invite is None or invite.org_id != org_id or invite.accepted_at is not None:
            raise NotFoundProblem("The invitation does not exist.")
        if invite.role is OrgRole.OWNER:
            await self._require(org_id, Permission.ORG_OWNERS_MANAGE)
        org = await self.orgs.get(org_id)
        if org is None:  # pragma: no cover - require_org already refused
            raise NotFoundProblem("The organisation does not exist or you cannot see it.")
        token = new_token()
        invite.token_hash = hash_token(token)
        invite.expires_at = datetime.now(UTC) + timedelta(days=INVITE_VALID_DAYS)
        await self.ctx.audit(
            "invite.resent",
            "invite",
            invite.id,
            org_id=org_id,
            data={"email": invite.email, "role": invite.role.value},
        )
        await self.ctx.commit()
        link = invite_link(str(self.ctx.services.settings.public_base_url), token)
        emailed = await self._send(org, invite.email, link)
        return CreatedInvite(invite=invite, link=None if emailed else link, emailed=emailed)

    async def withdraw(self, org_id: uuid.UUID, invite_id: uuid.UUID) -> None:
        """Delete a pending invitation."""
        await self._require(org_id, Permission.ORG_MEMBERS_MANAGE)
        invite = await self.invites.get(invite_id)
        if invite is None or invite.org_id != org_id or invite.accepted_at is not None:
            raise NotFoundProblem("The invitation does not exist.")
        await self.invites.delete(invite_id)
        await self.ctx.audit("invite.deleted", "invite", invite_id, org_id=org_id)
        await self.ctx.commit()

    async def _require(self, org_id: uuid.UUID, permission: Permission) -> None:
        await self.ctx.authorizer.require_org(self.ctx.principal, org_id, permission)

    async def _send(self, org: Organisation, email: str, link: str) -> bool:
        mailer = self.ctx.services.mailer
        if not mailer.enabled:
            return False
        body = (
            f"You are invited to join {org.name} on Stackweight.\n\n"
            f"Open this link to accept. It works once and expires in {INVITE_VALID_DAYS} days:\n"
            f"{link}\n\nIf you did not expect this, ignore this email.\n"
        )
        return await mailer.send(email, f"Join {org.name} on Stackweight", body)


async def find_open_invite(ctx: ServiceContext, token: str) -> Invite:
    """Return the live invitation for ``token``.

    Raises:
        NotFoundProblem: Unknown, used or expired.
    """
    if not token or len(token) > 128:
        raise NotFoundProblem(_INVALID)
    invite = await InviteRepository(ctx.db).get_by_token_hash(hash_token(token))
    if invite is None or invite.accepted_at is not None or invite.expires_at <= datetime.now(UTC):
        raise NotFoundProblem(_INVALID)
    return invite


async def accept_invite(ctx: ServiceContext, invite: Invite, user: User) -> None:
    """Make ``user`` a member through ``invite``, once.

    Raises:
        ForbiddenProblem: The invitation is for another email address.
        ConflictProblem: The user is already a member.
        NotFoundProblem: Someone used the invitation at the same moment.
    """
    if user.email.lower() != invite.email.lower():
        raise ForbiddenProblem(
            "This invitation is for another email address. Sign in with that address.",
            extra={"code": "invite_email_mismatch"},
        )
    orgs = OrgRepository(ctx.db)
    if await orgs.get_member(invite.org_id, user.id) is not None:
        raise ConflictProblem("You are already a member of this organisation.")
    if not await InviteRepository(ctx.db).mark_accepted(invite.id):
        raise NotFoundProblem(_INVALID)
    await orgs.add_member(invite.org_id, user.id, invite.role)
    await ctx.audit(
        "invite.accepted",
        "invite",
        invite.id,
        org_id=invite.org_id,
        data={"user_id": str(user.id), "role": invite.role.value},
    )
