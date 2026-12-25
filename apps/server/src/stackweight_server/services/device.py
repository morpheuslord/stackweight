"""Signing in from a machine without a browser, personal keys and the agent's project list.

The sign-in has the shape of RFC 8628: the machine asks for two codes, shows the short one,
and asks with the long one until a signed-in person has typed the short one in the web app and
said yes. Only hashes of both are stored. The key is made at the moment it is handed out, so
its text is never stored either, not even for the seconds between the yes and the next ask.
"""

from __future__ import annotations

import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from fastapi import Request
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.audit.service import AuditService
from stackweight_server.auth.agent_keys import AgentKeyService
from stackweight_server.auth.principal import Principal
from stackweight_server.auth.tokens import hash_token, new_token
from stackweight_server.auth.totp import TotpService
from stackweight_server.db.models import AgentKey, DeviceSignIn, Organisation, Project, User
from stackweight_server.history.extras import person
from stackweight_server.problems import (
    ConflictProblem,
    ForbiddenProblem,
    GoneProblem,
    NotFoundProblem,
    TooManyRequestsProblem,
    UnprocessableProblem,
)
from stackweight_server.rbac.permissions import Permission, ProjectRole
from stackweight_server.repositories.history import HistoryRepository
from stackweight_server.repositories.orgs import OrgRepository
from stackweight_server.repositories.projects import AgentKeyRepository, ProjectRepository
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.projects import ProjectService
from stackweight_server.state import AppServices

LETTERS: Final = "BCDFHJKLMNPQRTVWXY2345679"
"""No vowels, so no words; and of each pair that looks alike (0 O, 1 I, 5 S, 2 Z, 8 B, 6 G)
only one."""
_GROUP: Final = 4
_LIFE: Final = timedelta(minutes=10)
_KEPT: Final = timedelta(days=1)
"""How long an old attempt is kept before it is swept away."""
INTERVAL: Final = 5
"""Seconds a machine waits between two asks."""

_STARTS: Final = (20, 600)
"""Attempts one address may start, and in how many seconds."""
_ASKS: Final = (20, 60)
_GUESSES: Final = (20, 600)
"""Short codes one person, or one address, may try."""
_PROJECTS: Final = (30, 3600)

MOST_KEYS: Final = 50
"""Most personal keys in use a person may have."""
_ENDED: Final = "This code is too old or was used. Start signing in again."


@dataclass(frozen=True, slots=True)
class DeviceCodes:
    """The codes of a new attempt."""

    device_code: str
    user_code: str
    verify_url: str
    interval: int
    expires_in: int


@dataclass(frozen=True, slots=True)
class Asked:
    """An attempt as the person who typed its code sees it.

    Attributes:
        attempt: The attempt.
        needs_totp: Approving needs their authenticator code.
        may_change: The machine asked to change projects, and their role lets them allow it.
    """

    attempt: DeviceSignIn
    needs_totp: bool
    may_change: bool


@dataclass(frozen=True, slots=True)
class AgentProject:
    """A project an agent may work on."""

    project: Project
    org: Organisation
    role: ProjectRole | None
    can_push: bool
    head: str | None


@dataclass(frozen=True, slots=True)
class IssuedKey:
    """A personal key at the moment it is handed out."""

    token: str
    key: AgentKey
    user: str
    projects: list[AgentProject]


def _plain(user_code: str) -> str:
    """Return a short code as it is hashed: capitals, without dashes and spaces."""
    return re.sub(r"[\s-]", "", user_code).upper()


def _new_user_code() -> str:
    letters = "".join(secrets.choice(LETTERS) for _ in range(2 * _GROUP))
    return f"{letters[:_GROUP]}-{letters[_GROUP:]}"


def _machine_name(client_name: str) -> str:
    """Return the name a machine gave itself, as one line of text a person can trust to read."""
    name = " ".join("".join(c if c.isprintable() else " " for c in client_name).split())
    return name or "Unnamed machine"


async def _limit(services: AppServices, key: str, limit: tuple[int, int]) -> None:
    if not await services.rate_limiter.hit(key, *limit):
        raise TooManyRequestsProblem(
            "Too many attempts. Try again later.",
            headers={"Retry-After": str(await services.rate_limiter.retry_after(key))},
        )


class DeviceSignInService:
    """The device sign-in.

    Args:
        services: Shared application services.
        db: Database session; methods commit.
    """

    def __init__(self, services: AppServices, db: AsyncSession) -> None:
        """Keep the services and the session."""
        self.services = services
        self.db = db

    async def start(
        self, client_name: str, client_ip: str, *, changes: bool = False
    ) -> DeviceCodes:
        """Start an attempt; nobody has to be signed in for that.

        With ``changes`` the person is also asked whether the machine may change projects.

        Raises:
            TooManyRequestsProblem: This address started too many.
        """
        await _limit(self.services, f"device-start:{client_ip}", _STARTS)
        now = datetime.now(UTC)
        await self.db.execute(delete(DeviceSignIn).where(DeviceSignIn.expires_at < now - _KEPT))
        while True:
            user_code = _new_user_code()
            taken = await self.db.scalar(
                select(DeviceSignIn.id).where(
                    DeviceSignIn.user_code_hash == hash_token(_plain(user_code))
                )
            )
            if taken is None:
                break
        device_code = new_token()
        self.db.add(
            DeviceSignIn(
                device_code_hash=hash_token(device_code),
                user_code_hash=hash_token(_plain(user_code)),
                client_name=_machine_name(client_name),
                client_ip=client_ip[:64] or None,
                expires_at=now + _LIFE,
                asks_changes=changes,
            )
        )
        await self.db.commit()
        base = str(self.services.settings.public_base_url).rstrip("/")
        return DeviceCodes(
            device_code=device_code,
            user_code=user_code,
            verify_url=f"{base}/activate",
            interval=INTERVAL,
            expires_in=int(_LIFE.total_seconds()),
        )

    async def token(self, device_code: str, request: Request) -> IssuedKey | int:
        """Hand out the key once, or return the seconds to wait before the next ask.

        Raises:
            GoneProblem: The code is unknown, too old or used.
            ForbiddenProblem: The person said no, or may not sign in any more.
            TooManyRequestsProblem: The machine asks too often.
        """
        digest = hash_token(device_code)
        await _limit(self.services, f"device-ask:{digest}", _ASKS)
        found = await self.db.execute(
            select(DeviceSignIn).where(DeviceSignIn.device_code_hash == digest).with_for_update()
        )
        attempt = found.scalar_one_or_none()
        now = datetime.now(UTC)
        if attempt is None or attempt.used_at is not None or attempt.expires_at <= now:
            raise GoneProblem(_ENDED, extra={"code": "device_code_ended"})
        if attempt.approved is None:
            await self.db.rollback()
            return INTERVAL
        user = await self.db.get(User, attempt.user_id) if attempt.user_id else None
        if not attempt.approved or user is None or user.disabled_at is not None:
            attempt.used_at = now
            await self.db.commit()
            raise ForbiddenProblem("The sign-in was refused.", extra={"code": "device_refused"})
        attempt.used_at = now
        token, key = await AgentKeyService(self.db).generate_personal(
            user.id,
            attempt.client_name,
            expires_in_days=attempt.key_days or 1,
            changes=attempt.allow_changes,
        )
        await AuditService(self.db).record(
            Principal.for_user(user.id, is_superadmin=False),
            "agent_key.created",
            "agent_key",
            key.id,
            org_id=None,
            data={
                "name": key.name,
                "prefix": key.prefix,
                "expires_at": key.expires_at.isoformat(),
                "scopes": list(key.scopes),
                "personal": True,
            },
            request=request,
        )
        await self.db.commit()
        await self.db.refresh(key)
        principal = Principal.for_agent_key(key.id, None, key.scopes, on_behalf_of=user.id)
        ctx = ServiceContext(principal, self.db, self.services, request)
        return IssuedKey(token, key, person(user), await AgentProjectService(ctx).list())

    async def _waiting(self, ctx: ServiceContext, user_code: str) -> tuple[DeviceSignIn, User]:
        """Return the undecided attempt behind a short code, locked, and who is asking.

        Every try counts, whether the code is right or not, so codes cannot be guessed.
        """
        user_id = ctx.require_user()
        ip = ctx.request.client.host if ctx.request and ctx.request.client else ""
        await _limit(self.services, f"device-code:{user_id}", _GUESSES)
        await _limit(self.services, f"device-code-ip:{ip}", _GUESSES)
        found = await self.db.execute(
            select(DeviceSignIn)
            .where(
                DeviceSignIn.user_code_hash == hash_token(_plain(user_code)),
                DeviceSignIn.expires_at > datetime.now(UTC),
                DeviceSignIn.approved.is_(None),
            )
            .with_for_update()
        )
        attempt = found.scalar_one_or_none()
        user = await self.db.get(User, user_id)
        if attempt is None or user is None:
            raise NotFoundProblem(
                "No machine is waiting for this code. Check it, or start signing in again.",
                extra={"code": "device_code_unknown"},
            )
        return attempt, user

    async def look_up(self, ctx: ServiceContext, user_code: str) -> Asked:
        """Return the attempt behind a short code, and what approving it needs and offers.

        Raises:
            NotFoundProblem: No attempt waits for this code.
            TooManyRequestsProblem: The caller tried too many codes.
        """
        attempt, user = await self._waiting(ctx, user_code)
        may = attempt.asks_changes and await self._may_change(ctx, user.id)
        return Asked(attempt, needs_totp=user.totp_enabled, may_change=may)

    async def _may_change(self, ctx: ServiceContext, user_id: uuid.UUID) -> bool:
        """Whether a person's role lets them change at least one project.

        An administrator of an organisation without projects may change its first one.
        """
        me = Principal.for_user(user_id, is_superadmin=False)
        change = Permission.PROJECT_SETTINGS_UPDATE
        orgs = [o.id for o, _ in await OrgRepository(self.db).list_for_user(user_id)]
        for org_id in orgs:
            if change in await ctx.authorizer.org_permissions(me, org_id):
                return True
        projects = await ProjectRepository(self.db).list_for_orgs(orgs)
        access = await ctx.authorizer.projects_access(me, projects)
        return any(change in a.permissions for a in access.values())

    async def decide(
        self,
        ctx: ServiceContext,
        user_code: str,
        *,
        approve: bool,
        totp_code: str | None,
        expires_in_days: int,
        allow_changes: bool = False,
    ) -> None:
        """Let a machine sign in as the caller, or refuse it.

        Raises:
            NotFoundProblem: No attempt waits for this code.
            UnprocessableProblem: It is allowed to change projects without having asked.
            ForbiddenProblem: The caller has a second factor and did not give a current code, or
                allows changes that their own role does not.
            ConflictProblem: The caller has too many keys.
            TooManyRequestsProblem: The caller tried too many codes.
        """
        attempt, user = await self._waiting(ctx, user_code)
        if approve:
            if allow_changes and not attempt.asks_changes:
                raise UnprocessableProblem(
                    "The machine did not ask to change projects.",
                    extra={"code": "changes_not_asked"},
                )
            if allow_changes and not await self._may_change(ctx, user.id):
                raise ForbiddenProblem(
                    "Your role does not allow you to change any project.",
                    extra={"code": "changes_not_allowed"},
                )
            await self._second_factor(user, totp_code)
            now = datetime.now(UTC)
            keys = await AgentKeyRepository(self.db).list_for_user(user.id)
            if sum(k.revoked_at is None and k.expires_at > now for k in keys) >= MOST_KEYS:
                raise ConflictProblem(
                    f"You have {MOST_KEYS} personal keys. Revoke one you do not use.",
                    extra={"code": "too_many_keys"},
                )
        attempt.approved = approve
        attempt.user_id = user.id
        attempt.decided_at = datetime.now(UTC)
        attempt.key_days = expires_in_days if approve else None
        attempt.allow_changes = approve and allow_changes
        await ctx.audit(
            "device.approved" if approve else "device.refused",
            "device_sign_in",
            attempt.id,
            org_id=None,
            data={
                "client_name": attempt.client_name,
                "client_ip": attempt.client_ip,
                "allow_changes": attempt.allow_changes,
            },
        )
        await ctx.commit()

    async def _second_factor(self, user: User, code: str | None) -> None:
        if not user.totp_enabled:
            return
        if not code:
            raise ForbiddenProblem(
                "Type the code your authenticator app shows.", extra={"code": "totp_required"}
            )
        totp = TotpService(self.db, self.services.secret_box, self.services.redis)
        if not await totp.verify(user, code):
            raise ForbiddenProblem("The code is not correct.", extra={"code": "totp_invalid"})


class PersonalKeyService:
    """The caller's personal keys.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx

    async def list(self) -> list[AgentKey]:
        """Return the caller's keys, the newest first, without any secret."""
        return await AgentKeyRepository(self.ctx.db).list_for_user(self.ctx.user_id)

    async def revoke(self, key_id: uuid.UUID) -> None:
        """Revoke one of the caller's keys; a personal key may revoke only itself.

        Raises:
            NotFoundProblem: The caller has no such key.
        """
        principal = self.ctx.principal
        key = await AgentKeyRepository(self.ctx.db).get(key_id)
        itself = principal.agent_key_id == key_id
        if key is None or key.user_id is None or not (itself or key.user_id == principal.user_id):
            raise NotFoundProblem("The key does not exist.")
        await AgentKeyService(self.ctx.db).revoke(key_id)
        await self.ctx.audit(
            "agent_key.revoked",
            "agent_key",
            key.id,
            org_id=None,
            data={"prefix": key.prefix, "personal": True},
        )
        await self.ctx.commit()


class AgentProjectService:
    """The projects an agent may work on.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx

    async def list(self) -> list[AgentProject]:
        """Return the projects the caller may read, by name.

        The number of queries grows with the caller's organisations, not with the projects.
        """
        db, principal = self.ctx.db, self.ctx.principal
        projects: list[Project] = []
        orgs: dict[uuid.UUID, Organisation] = {}
        if principal.person_id is not None:
            for org, _ in await OrgRepository(db).list_for_user(principal.person_id):
                if not await self.ctx.authorizer.mfa_blocked(principal, org.id):
                    orgs[org.id] = org
            projects = await ProjectRepository(db).list_for_orgs(orgs.keys())
        elif principal.agent_project_id is not None:
            own = await db.get(Project, principal.agent_project_id)
            org_of = await db.get(Organisation, own.org_id) if own is not None else None
            if own is not None and org_of is not None:
                projects, orgs = [own], {org_of.id: org_of}
        access = await self.ctx.authorizer.projects_access(principal, projects)
        push = {Permission.SCAN_SUBMIT, Permission.SCAN_CREATE}
        seen = [p for p in projects if access[p.id].permissions]
        heads = await HistoryRepository(db).newest([p.id for p in seen])
        return [
            AgentProject(
                project=p,
                org=orgs[p.org_id],
                role=access[p.id].role,
                can_push=bool(push & access[p.id].permissions),
                head=heads.get(p.id) if Permission.SCAN_READ in access[p.id].permissions else None,
            )
            for p in seen
        ]

    async def create(self, name: str, slug: str | None, org_id: uuid.UUID | None) -> AgentProject:
        """Create a project where the person behind the caller may.

        Raises:
            ForbiddenProblem: The caller is a project's key, or may create none there.
            UnprocessableProblem: There are several organisations to choose from.
            ConflictProblem: The slug is taken.
        """
        principal = self.ctx.principal
        who = principal.person_id
        if who is None:
            raise ForbiddenProblem(
                "A project's key works on that project only. Sign in as yourself.",
                extra={"code": "personal_key_required"},
            )
        await _limit(self.ctx.services, f"agent-projects:{who}", _PROJECTS)
        orgs = [
            org
            for org, _ in await OrgRepository(self.ctx.db).list_for_user(who)
            if org_id in (None, org.id)
            and await self.ctx.authorizer.may_create_projects(principal, org.id)
        ]
        if not orgs:
            raise ForbiddenProblem(
                "You may not create projects there. Ask an administrator of the organisation.",
                extra={"code": "project_create_not_allowed"},
            )
        if len(orgs) > 1:
            raise UnprocessableProblem(
                "Say which organisation the project belongs to.",
                extra={
                    "code": "org_required",
                    "orgs": [{"id": str(o.id), "name": o.name, "slug": o.slug} for o in orgs],
                },
            )
        org = orgs[0]
        chosen = slug or await self._free_slug(org.id, name)
        project = await ProjectService(self.ctx).add(org.id, name, chosen, who)
        # The caller's access was worked out before the project, and its grant, were there.
        fresh = ServiceContext(principal, self.ctx.db, self.ctx.services, self.ctx.request)
        access = await fresh.authorizer.project_access(principal, project.id)
        push = {Permission.SCAN_SUBMIT, Permission.SCAN_CREATE}
        return AgentProject(project, org, access.role, bool(push & access.permissions), None)

    async def _free_slug(self, org_id: uuid.UUID, name: str) -> str:
        """Return a slug made from a name, with a number when the plain one is taken."""
        base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:56].strip("-") or "project"
        projects = ProjectRepository(self.ctx.db)
        slug, number = base, 1
        while await projects.get_by_slug(org_id, slug) is not None:
            number += 1
            slug = f"{base}-{number}"
        return slug
