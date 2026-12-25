"""Signing in from a machine without a browser, personal keys and the agent's project list."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import AgentKey, DeviceSignIn, Organisation, Project
from stackweight_server.problems import Problem
from stackweight_server.rbac.permissions import ProjectRole
from stackweight_server.services.context import ServiceContext
from stackweight_server.state import AppServices


@dataclass(frozen=True, slots=True)
class DeviceCodes:
    """The codes of a new attempt."""

    device_code: str
    user_code: str
    verify_url: str
    interval: int
    expires_in: int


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


class DeviceSignInService:
    """The device sign-in, in the shape of RFC 8628."""

    def __init__(self, services: AppServices, db: AsyncSession) -> None:
        """Keep the services and the session."""
        self.services = services
        self.db = db

    async def start(self, client_name: str, client_ip: str) -> DeviceCodes:
        """Start an attempt."""
        raise Problem(status=501)

    async def token(self, device_code: str, request: Request) -> IssuedKey | int:
        """Hand out the key, or return the seconds to wait."""
        raise Problem(status=501)

    async def look_up(self, ctx: ServiceContext, user_code: str) -> tuple[DeviceSignIn, bool]:
        """Return the attempt behind a short code."""
        raise Problem(status=501)

    async def decide(
        self,
        ctx: ServiceContext,
        user_code: str,
        *,
        approve: bool,
        totp_code: str | None,
        expires_in_days: int,
    ) -> None:
        """Approve or refuse an attempt."""
        raise Problem(status=501)


class PersonalKeyService:
    """The caller's personal keys."""

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx

    async def list(self) -> list[AgentKey]:
        """Return the keys."""
        raise Problem(status=501)

    async def revoke(self, key_id: uuid.UUID) -> None:
        """Revoke one."""
        raise Problem(status=501)


class AgentProjectService:
    """The agent's project list."""

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx

    async def list(self) -> list[AgentProject]:
        """Return the projects."""
        raise Problem(status=501)

    async def create(self, name: str, slug: str | None, org_id: uuid.UUID | None) -> AgentProject:
        """Create one."""
        raise Problem(status=501)
