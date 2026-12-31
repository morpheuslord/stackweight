"""Instance administration: every user and organisation, for superadmins only."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from stackweight_server.auth.agent_keys import AgentKeyService
from stackweight_server.db.models import AgentKey, AuditEvent, User
from stackweight_server.problems import ConflictProblem, NotFoundProblem, TooManyRequestsProblem
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.admin import InstanceRepository, OrgCounts
from stackweight_server.repositories.audit import AuditFilter, AuditRepository
from stackweight_server.repositories.projects import AgentKeyRepository
from stackweight_server.repositories.users import UserRepository
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.mailer import MailError, recipient_domain
from stackweight_server.state import AppServices

#: Test messages one administrator may send per sign-in rate limit window.
MAIL_TESTS_PER_WINDOW = 10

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

    async def audit_log(
        self, where: AuditFilter, *, limit: int
    ) -> tuple[list[AuditEvent], dict[uuid.UUID, User]]:
        """Return instance events (those of no organisation), newest first, and their actors."""
        self._require(Permission.INSTANCE_SETTINGS_UPDATE)
        repo = AuditRepository(self.ctx.db)
        events = await repo.list_events(where, limit=limit)
        return events, await repo.actors(events)

    def mail_status(self) -> None:
        """Check that the caller may read and test the mail settings."""
        self._require(Permission.INSTANCE_SETTINGS_UPDATE)

    async def send_test_mail(self, to: str | None) -> tuple[str, str | None]:
        """Send a test message, to the caller unless ``to`` is given.

        Returns:
            The recipient, and ``None`` when the provider accepted the message or a safe
            explanation when it did not.

        Raises:
            TooManyRequestsProblem: More than ``MAIL_TESTS_PER_WINDOW`` tests in one window.
        """
        self._require(Permission.INSTANCE_SETTINGS_UPDATE)
        services = self.ctx.services
        key = f"mail-test:{self.ctx.user_id}"
        window = services.settings.login_window_seconds
        if not await services.rate_limiter.hit(key, MAIL_TESTS_PER_WINDOW, window):
            raise TooManyRequestsProblem.after(
                "Too many test messages.", await services.rate_limiter.retry_after(key)
            )
        if to is None:
            caller = await self.users.get(self.ctx.user_id)
            if caller is None:  # pragma: no cover - the session's user exists
                raise NotFoundProblem("No user has that id.")
            to = caller.email
        error: str | None = None
        try:
            await services.mailer.deliver(to, "Stackweight test message", mail_test_body(services))
        except MailError as exc:
            error = str(exc)
        await self.ctx.audit(
            "instance.mail.tested",
            "user",
            self.ctx.user_id,
            org_id=None,
            data={
                "provider": services.mailer.provider,
                "recipient_domain": recipient_domain(to),
                "sent": error is None,
            },
        )
        await self.ctx.commit()
        return to, error

    async def scanner_keys(self) -> list[AgentKey]:
        """Return the keys of scanners that work for every project."""
        self._require(Permission.INSTANCE_SETTINGS_UPDATE)
        return await AgentKeyRepository(self.ctx.db).list_scanners()

    async def create_scanner_key(self, name: str, expires_in_days: int) -> tuple[str, AgentKey]:
        """Create such a key; return the plaintext, which is shown only now."""
        self._require(Permission.INSTANCE_SETTINGS_UPDATE)
        token, key = await AgentKeyService(self.ctx.db).generate_scanner(
            name, created_by=self.ctx.user_id, expires_in_days=expires_in_days
        )
        data = {"name": name, "prefix": key.prefix, "scopes": list(key.scopes)}
        await self.ctx.audit("agent_key.created", "agent_key", key.id, org_id=None, data=data)
        await self.ctx.commit()
        return token, key

    async def revoke_scanner_key(self, key_id: uuid.UUID) -> None:
        """Revoke such a key. It stops working at once.

        Raises:
            NotFoundProblem: It does not exist, or it is a key of a project or a person.
        """
        if key_id not in {k.id for k in await self.scanner_keys()}:
            raise NotFoundProblem("The scanner key does not exist.")
        await AgentKeyService(self.ctx.db).revoke(key_id)
        await self.ctx.audit("agent_key.revoked", "agent_key", key_id, org_id=None)
        await self.ctx.commit()

    def _require(self, permission: Permission) -> None:
        self.ctx.authorizer.require_instance(self.ctx.principal, permission)

    async def _audit(self, action: str, user_id: uuid.UUID) -> None:
        await self.ctx.audit(action, "user", user_id, org_id=None)


def mail_test_body(services: AppServices) -> str:
    """The text of a test message: which server sent it and through which provider."""
    base = str(services.settings.public_base_url).rstrip("/")
    return (
        f"This is a test message from the Stackweight server at {base}.\n\n"
        f"It was sent through the {services.mailer.provider} mail provider. If you can read "
        "it, invitations and password reset links will reach people too.\n"
    )
