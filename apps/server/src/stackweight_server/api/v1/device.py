"""Signing in with a short code from a machine without a browser, and personal keys."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from stackweight_server.api.v1.agent_keys import AgentKeyOut
from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.schemas import Name, Slug, StrictModel
from stackweight_server.auth.agent_keys import DEFAULT_EXPIRY_DAYS, MAX_EXPIRY_DAYS
from stackweight_server.auth.deps import DbSession, Services, client_host
from stackweight_server.rbac.permissions import AgentKeyScope, ProjectRole
from stackweight_server.services.device import (
    AgentProject,
    AgentProjectService,
    DeviceSignInService,
    IssuedKey,
    PersonalKeyService,
)

router = APIRouter(tags=["agent"])

_LIMITED: Final[dict[int | str, dict[str, Any]]] = {429: {"description": "Too many attempts"}}
UserCode = Annotated[str, Field(min_length=8, max_length=20)]


class DeviceIn(StrictModel):
    """The machine that wants to sign in."""

    client_name: Annotated[str, Field(min_length=1, max_length=100)]
    """Its name, shown to the person and given to the key."""
    allow_changes: bool = False
    """Also ask for ``project.settings``: to change projects where the person may."""


class DeviceOut(BaseModel):
    """The two codes of one attempt. Show ``user_code``; keep ``device_code`` to yourself."""

    device_code: str
    user_code: str
    """Eight letters and digits in two groups, without ones that look alike."""
    verify_url: str
    """Where the person types ``user_code``."""
    interval: int
    """Seconds to wait between two asks."""
    expires_in: int
    """Seconds until both codes stop working."""


class DeviceTokenIn(StrictModel):
    """The secret code of the attempt."""

    device_code: Annotated[str, Field(min_length=16, max_length=200)]


class DevicePendingOut(BaseModel):
    """Nobody has decided yet; ask again after ``interval`` seconds."""

    status: Literal["pending"] = "pending"
    interval: int


class OrgRefOut(BaseModel):
    """An organisation, for choosing where a project belongs."""

    id: uuid.UUID
    name: str
    slug: str


class AgentProjectOut(BaseModel):
    """A project the key may work on."""

    id: uuid.UUID
    name: str
    slug: str
    org: OrgRefOut
    role: ProjectRole | None
    can_push: bool
    head: str | None
    """The short id of the newest scan on ``main``."""

    @classmethod
    def of(cls, item: AgentProject) -> AgentProjectOut:
        """Build from a project, its organisation and the caller's access."""
        return cls(
            id=item.project.id,
            name=item.project.name,
            slug=item.project.slug,
            org=OrgRefOut(id=item.org.id, name=item.org.name, slug=item.org.slug),
            role=item.role,
            can_push=item.can_push,
            head=item.head,
        )


class DeviceTokenOut(BaseModel):
    """The personal key, shown only here, and the projects it may work on."""

    key: str
    key_id: uuid.UUID
    expires_at: datetime
    scopes: list[AgentKeyScope]
    user: str
    """The name of who approved it."""
    projects: list[AgentProjectOut]

    @classmethod
    def of(cls, issued: IssuedKey) -> DeviceTokenOut:
        """Build from the key that was handed out."""
        return cls(
            key=issued.token,
            key_id=issued.key.id,
            expires_at=issued.key.expires_at,
            scopes=[AgentKeyScope(s) for s in issued.key.scopes],
            user=issued.user,
            projects=[AgentProjectOut.of(p) for p in issued.projects],
        )


class DeviceCodeIn(StrictModel):
    """The short code, as the person typed it; case, spaces and dashes do not matter."""

    user_code: UserCode


class DeviceDecisionIn(DeviceCodeIn):
    """Whether the machine may sign in as the caller."""

    approve: bool
    totp_code: Annotated[str | None, Field(max_length=20)] = None
    """The caller's current authenticator code; needed to approve when they have one."""
    expires_in_days: Annotated[int, Field(ge=1, le=MAX_EXPIRY_DAYS)] = DEFAULT_EXPIRY_DAYS
    allow_changes: bool = False
    """Give the key ``project.settings``; only when the machine asked for it."""


class DeviceAttemptOut(BaseModel):
    """What asks to sign in, for the person to recognise."""

    client_name: str
    client_ip: str | None
    asked_at: datetime
    expires_at: datetime
    needs_totp: bool
    """Whether approving needs the caller's authenticator code."""
    asks_changes: bool = False
    """Whether it also asks to change projects."""
    may_change: bool = False
    """Whether the caller's role lets them allow that."""


class AgentProjectIn(StrictModel):
    """A new project. ``org_id`` may be left out when there is only one organisation."""

    name: Name
    slug: Slug | None = None
    """Made from the name when left out."""
    org_id: uuid.UUID | None = None


@router.post(
    "/auth/device", status_code=201, summary="Start signing in with a code", responses=_LIMITED
)
async def start_device(
    body: DeviceIn, request: Request, services: Services, db: DbSession
) -> DeviceOut:
    """Return a code for the person to type in the web app and one for the machine to ask with."""
    started = await DeviceSignInService(services, db).start(
        body.client_name, client_host(request), changes=body.allow_changes
    )
    return DeviceOut.model_validate(started, from_attributes=True)


@router.post(
    "/auth/device/token",
    summary="Ask whether the code was approved",
    responses={
        202: {"model": DevicePendingOut, "description": "Nobody has decided yet"},
        403: {"description": "The person said no"},
        410: {"description": "The code is too old, was used or never existed"},
        **_LIMITED,
    },
)
async def device_token(
    body: DeviceTokenIn, request: Request, services: Services, db: DbSession
) -> DeviceTokenOut:
    """Return the key once, after the person approved."""
    issued = await DeviceSignInService(services, db).token(body.device_code, request)
    if isinstance(issued, int):
        pending = DevicePendingOut(interval=issued)
        return Response(  # type: ignore[return-value]
            pending.model_dump_json(),
            status_code=202,
            media_type="application/json",
            headers={"Retry-After": str(issued)},
        )
    return DeviceTokenOut.of(issued)


@router.post(
    "/auth/device/lookup",
    summary="See what a code asks for",
    responses={404: {"description": "No such code, or it is too old"}, **_LIMITED},
)
async def look_up_device(body: DeviceCodeIn, ctx: Context) -> DeviceAttemptOut:
    """Return the machine behind a short code, so the person can check it is theirs."""
    asked = await DeviceSignInService(ctx.services, ctx.db).look_up(ctx, body.user_code)
    found = asked.attempt
    return DeviceAttemptOut(
        client_name=found.client_name,
        client_ip=found.client_ip,
        asked_at=found.created_at,
        expires_at=found.expires_at,
        needs_totp=asked.needs_totp,
        asks_changes=found.asks_changes,
        may_change=asked.may_change,
    )


@router.post(
    "/auth/device/decide",
    status_code=204,
    summary="Approve or refuse a code",
    responses={
        403: {"description": "The authenticator code is missing or wrong"},
        404: {"description": "No such code, or it is too old"},
        **_LIMITED,
    },
)
async def decide_device(body: DeviceDecisionIn, ctx: Context) -> Response:
    """Let the machine sign in as the caller, or refuse it. Each code is decided once."""
    await DeviceSignInService(ctx.services, ctx.db).decide(
        ctx,
        body.user_code,
        approve=body.approve,
        totp_code=body.totp_code,
        expires_in_days=body.expires_in_days,
        allow_changes=body.allow_changes,
    )
    return Response(status_code=204)


@router.get("/auth/agent-keys", summary="List your personal keys")
async def list_personal_keys(ctx: Context) -> list[AgentKeyOut]:
    """Return the keys made by signing in with a code, without their secrets."""
    return [AgentKeyOut.of(k) for k in await PersonalKeyService(ctx).list()]


@router.delete("/auth/agent-keys/{key_id}", status_code=204, summary="Revoke a personal key")
async def revoke_personal_key(key_id: uuid.UUID, ctx: Context) -> Response:
    """Revoke one of your keys. A personal key may revoke itself, which is how it signs out."""
    await PersonalKeyService(ctx).revoke(key_id)
    return Response(status_code=204)


@router.get("/agent/projects", summary="List projects to work on")
async def agent_projects(ctx: Context) -> list[AgentProjectOut]:
    """Return the projects the caller may read: a person's, or a project key's own."""
    return [AgentProjectOut.of(p) for p in await AgentProjectService(ctx).list()]


@router.post("/agent/projects", status_code=201, summary="Create a project from the agent")
async def create_agent_project(body: AgentProjectIn, ctx: Context) -> AgentProjectOut:
    """Create a project where the person may (``project.create``)."""
    created = await AgentProjectService(ctx).create(body.name, body.slug, body.org_id)
    return AgentProjectOut.of(created)
