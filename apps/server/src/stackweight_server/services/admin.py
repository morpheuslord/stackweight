"""Instance administration: every user and organisation, for superadmins only."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from stackweight_server.db.models import User
from stackweight_server.problems import ConflictProblem, NotFoundProblem
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.admin import InstanceRepository, OrgCounts
from stackweight_server.repositories.users import UserRepository
from stackweight_server.services.context import ServiceContext

_LAST_SUPERADMIN = (
    "The instance needs at least one enabled superadmin. Give someone else instance "
    "administration first."
)


class AdminService:
    """Instance administration endpoints. Every method checks an instance permission first.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and its repositories."""
        self.ctx = ctx
        self.instance = InstanceRepository(ctx.db)
        self.users = UserRepository(ctx.db)

    async def list_users(self) -> list[tuple[User, list[str]]]:
        """Return every user with the slugs of their organisations."""
        self._require(Permission.INSTANCE_USERS_MANAGE)
        users = await self.instance.list_users()
        slugs = await self.instance.org_slugs_by_user([u.id for u in users])
        return [(u, slugs.get(u.id, [])) for u in users]

    async def list_orgs(self) -> list[OrgCounts]:
        """Return every organisation with its member and project counts."""
        self._require(Permission.INSTANCE_SETTINGS_UPDATE)
        return await self.instance.list_orgs()

    async def update_user(
        self, user_id: uuid.UUID, *, disabled: bool | None, is_superadmin: bool | None
    ) -> tuple[User, list[str]]:
        """Disable or enable a user, or grant or revoke instance administration.

        Disabling a user ends every session they have. Nobody can disable themselves, and
        the last enabled superadmin can be neither disabled nor demoted.

        Raises:
            NotFoundProblem: No user has that id.
            ConflictProblem: The change would leave no enabled superadmin, or the caller
                tried to disable their own account.
        """
        self._require(Permission.INSTANCE_USERS_MANAGE)
        user = await self.users.get(user_id)
        if user is None:
            raise NotFoundProblem("No user has that id.")
        disabling = disabled is True and user.disabled_at is None
        enabling = disabled is False and user.disabled_at is not None
        granting = is_superadmin is True and not user.is_superadmin
        revoking = is_superadmin is False and user.is_superadmin
        if disabling and user.id == self.ctx.user_id:
            raise ConflictProblem(
                "You cannot disable your own account.", extra={"code": "cannot_disable_self"}
            )
        if (disabling or revoking) and user.is_superadmin and user.disabled_at is None:
            active = await self.instance.lock_active_superadmins()
            if active <= {user.id}:
                raise ConflictProblem(_LAST_SUPERADMIN, extra={"code": "last_superadmin"})
        if disabling:
            user.disabled_at = datetime.now(UTC)
            await self._audit("instance.user.disabled", user.id)
        if enabling:
            user.disabled_at = None
            await self._audit("instance.user.enabled", user.id)
        if granting:
            user.is_superadmin = True
            await self._audit("instance.user.superadmin_granted", user.id)
        if revoking:
            user.is_superadmin = False
            await self._audit("instance.user.superadmin_revoked", user.id)
        await self.ctx.commit()
        if disabling:
            await self.ctx.services.sessions.revoke_all(user.id)
        slugs = await self.instance.org_slugs_by_user([user.id])
        return user, slugs.get(user.id, [])

    def _require(self, permission: Permission) -> None:
        self.ctx.authorizer.require_instance(self.ctx.principal, permission)

    async def _audit(self, action: str, user_id: uuid.UUID) -> None:
        await self.ctx.audit(action, "user", user_id, org_id=None)
