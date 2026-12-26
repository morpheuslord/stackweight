"""Organisations, their members and the audit log."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from stackweight_server.db.models import AuditEvent, Organisation, OrgMember, User
from stackweight_server.org_settings import OrgSettings
from stackweight_server.problems import (
    ConflictProblem,
    NotFoundProblem,
    UnprocessableProblem,
)
from stackweight_server.rbac.permissions import OrgRole, Permission
from stackweight_server.repositories.audit import AuditFilter, AuditRepository
from stackweight_server.repositories.orgs import OrgRepository, TeamRepository
from stackweight_server.repositories.projects import GrantRepository
from stackweight_server.repositories.users import UserRepository
from stackweight_server.services.context import ServiceContext

_LAST_OWNER = "An organisation needs at least one owner. Make someone else an owner first."


class OrgService:
    """Organisation endpoints. Every method checks permissions before it reads or writes.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and its repositories."""
        self.ctx = ctx
        self.orgs = OrgRepository(ctx.db)
        self.users = UserRepository(ctx.db)

    async def list_mine(self) -> list[tuple[Organisation, OrgRole]]:
        """Return the caller's organisations and their role in each."""
        return await self.orgs.list_for_user(self.ctx.user_id)

    async def create(self, name: str, slug: str) -> Organisation:
        """Create an organisation with the caller as its owner.

        Raises:
            ForbiddenProblem: Self-service is off and the caller is not a superadmin.
            ConflictProblem: The slug is taken.
        """
        user_id = self.ctx.user_id
        if not self.ctx.services.settings.self_service_orgs:
            self.ctx.authorizer.require_instance(
                self.ctx.principal, Permission.INSTANCE_ORGS_CREATE
            )
        if await self.orgs.get_by_slug(slug) is not None:
            raise ConflictProblem("That slug is taken. Choose another.")
        org = await self.orgs.add(name, slug, OrgSettings().model_dump(mode="json"))
        await self.orgs.add_member(org.id, user_id, OrgRole.OWNER)
        await self.ctx.audit(
            "org.created", "organisation", org.id, org_id=org.id, data={"slug": slug}
        )
        await self._commit_unique("That slug is taken. Choose another.")
        return org

    async def get(self, org_id: uuid.UUID) -> tuple[Organisation, frozenset[Permission]]:
        """Return an organisation and the caller's permissions in it."""
        await self.ctx.authorizer.require_org(self.ctx.principal, org_id, Permission.ORG_READ)
        org = await self._org(org_id)
        return org, await self.ctx.authorizer.org_permissions(self.ctx.principal, org_id)

    async def update(
        self, org_id: uuid.UUID, *, name: str | None, settings: dict[str, Any] | None
    ) -> Organisation:
        """Rename an organisation or change some of its settings.

        Raises:
            UnprocessableProblem: A setting has the wrong type or is unknown.
        """
        await self._require(org_id, Permission.ORG_SETTINGS_UPDATE)
        org = await self._org(org_id)
        # Two people can change two settings at once: the second waits and adds to the first.
        await self.ctx.db.refresh(org, with_for_update=True)
        changed: list[str] = []
        if name is not None and name != org.name:
            org.name = name
            changed.append("name")
        if settings:
            merged = {**OrgSettings.of(org.settings).model_dump(mode="json"), **settings}
            try:
                new = OrgSettings.model_validate(merged)
            except ValidationError as exc:
                raise UnprocessableProblem(
                    "One of the settings is not valid.",
                    extra={
                        "errors": [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]
                    },
                ) from exc
            org.settings = new.model_dump(mode="json")
            changed.extend(f"settings.{key}" for key in sorted(settings))
        await self.ctx.audit(
            "org.updated", "organisation", org.id, org_id=org.id, data={"changed": changed}
        )
        await self.ctx.commit()
        return org

    async def delete(self, org_id: uuid.UUID) -> None:
        """Delete an organisation and everything in it."""
        await self._require(org_id, Permission.ORG_DELETE)
        org = await self._org(org_id)
        await self.ctx.audit(
            "org.deleted", "organisation", org.id, org_id=org.id, data={"slug": org.slug}
        )
        await self.orgs.delete(org_id)
        await self.ctx.commit()

    async def members(self, org_id: uuid.UUID) -> list[tuple[OrgMember, User]]:
        """Return the members of an organisation."""
        await self._require(org_id, Permission.ORG_READ)
        return await self.orgs.list_members_with_users(org_id)

    async def add_member(
        self, org_id: uuid.UUID, email: str, role: OrgRole
    ) -> tuple[OrgMember, User]:
        """Add an existing user to the organisation.

        Raises:
            UnprocessableProblem: No account has that email; send an invitation instead.
            ConflictProblem: The user is already a member.
        """
        await self._require(org_id, Permission.ORG_MEMBERS_MANAGE)
        if role is OrgRole.OWNER:
            await self._require(org_id, Permission.ORG_OWNERS_MANAGE)
        user = await self.users.get_by_email(email)
        if user is None:
            raise UnprocessableProblem(
                "No account uses that email. Send an invitation instead.",
                extra={"code": "no_such_user"},
            )
        if await self.orgs.get_member(org_id, user.id) is not None:
            raise ConflictProblem("That person is already a member.")
        member = await self.orgs.add_member(org_id, user.id, role)
        await self.ctx.audit(
            "org.member.added", "user", user.id, org_id=org_id, data={"role": role.value}
        )
        await self._commit_unique("That person is already a member.")
        return member, user

    async def change_role(
        self, org_id: uuid.UUID, user_id: uuid.UUID, role: OrgRole
    ) -> tuple[OrgMember, User]:
        """Change a member's role. Only owners can make or unmake owners.

        Raises:
            ConflictProblem: This would leave the organisation without an owner.
        """
        await self._require(org_id, Permission.ORG_MEMBERS_MANAGE)
        member = await self._member(org_id, user_id)
        if OrgRole.OWNER in (role, member.role):
            await self._require(org_id, Permission.ORG_OWNERS_MANAGE)
        if member.role is OrgRole.OWNER and role is not OrgRole.OWNER:
            await self._keep_an_owner(org_id)
        previous = member.role
        member.role = role
        await self.ctx.audit(
            "org.member.role_changed",
            "user",
            user_id,
            org_id=org_id,
            data={"from": previous.value, "to": role.value},
        )
        await self.ctx.commit()
        user = await self.users.get(user_id)
        if user is None:  # pragma: no cover - the membership row references the user
            raise NotFoundProblem("That person is not a member of this organisation.")
        return member, user

    async def remove_member(self, org_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Remove a member, their team memberships and their direct project grants."""
        await self._require(org_id, Permission.ORG_MEMBERS_MANAGE)
        member = await self._member(org_id, user_id)
        if member.role is OrgRole.OWNER:
            await self._require(org_id, Permission.ORG_OWNERS_MANAGE)
            await self._keep_an_owner(org_id)
        await TeamRepository(self.ctx.db).remove_user_from_org_teams(org_id, user_id)
        await GrantRepository(self.ctx.db).delete_user_grants_in_org(org_id, user_id)
        await self.orgs.remove_member(org_id, user_id)
        await self.ctx.audit(
            "org.member.removed", "user", user_id, org_id=org_id, data={"role": member.role.value}
        )
        await self.ctx.commit()

    async def audit_log(
        self, where: AuditFilter, *, limit: int
    ) -> tuple[list[AuditEvent], dict[uuid.UUID, User]]:
        """Return the organisation's audit events, newest first, and the users who acted."""
        if where.org_id is None:  # pragma: no cover - the route always passes one
            raise NotFoundProblem("The organisation does not exist or you cannot see it.")
        await self._require(where.org_id, Permission.ORG_AUDIT_READ)
        repo = AuditRepository(self.ctx.db)
        events = await repo.list_events(where, limit=limit)
        return events, await repo.actors(events)

    async def audit_actions(self, org_id: uuid.UUID) -> list[str]:
        """Return the action names in the organisation's audit log, for filters."""
        await self._require(org_id, Permission.ORG_AUDIT_READ)
        return await AuditRepository(self.ctx.db).actions(org_id)

    async def _require(self, org_id: uuid.UUID, permission: Permission) -> None:
        await self.ctx.authorizer.require_org(self.ctx.principal, org_id, permission)

    async def _org(self, org_id: uuid.UUID) -> Organisation:
        org = await self.orgs.get(org_id)
        if org is None:
            raise NotFoundProblem("The organisation does not exist or you cannot see it.")
        return org

    async def _member(self, org_id: uuid.UUID, user_id: uuid.UUID) -> OrgMember:
        member = await self.orgs.get_member(org_id, user_id)
        if member is None:
            raise NotFoundProblem("That person is not a member of this organisation.")
        return member

    async def _keep_an_owner(self, org_id: uuid.UUID) -> None:
        if await self.orgs.count_owners(org_id) <= 1:
            raise ConflictProblem(_LAST_OWNER, extra={"code": "last_owner"})

    async def _commit_unique(self, message: str) -> None:
        try:
            await self.ctx.commit()
        except IntegrityError as exc:
            await self.ctx.db.rollback()
            raise ConflictProblem(message) from exc
