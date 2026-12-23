"""Agent keys: managed by project maintainers, used by the scan agent."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.schemas import Name, StrictModel
from stackweight_server.auth.agent_keys import DEFAULT_EXPIRY_DAYS, MAX_EXPIRY_DAYS
from stackweight_server.auth.deps import DbSession, PrincipalDep
from stackweight_server.db.models import AgentKey
from stackweight_server.problems import ForbiddenProblem, UnauthorizedProblem
from stackweight_server.rbac.permissions import AgentKeyScope
from stackweight_server.repositories.projects import AgentKeyRepository, ProjectRepository
from stackweight_server.services.projects import ProjectService

router = APIRouter(tags=["agent keys"])


class AgentKeyIn(StrictModel):
    """A new key's name, lifetime in days and scopes."""

    name: Name
    expires_in_days: Annotated[int, Field(ge=1, le=MAX_EXPIRY_DAYS)] = DEFAULT_EXPIRY_DAYS
    scopes: Annotated[list[AgentKeyScope], Field(min_length=1, max_length=4)] = Field(
        default_factory=lambda: [AgentKeyScope.SCAN_SUBMIT]
    )
    """What the key may do on its project: ``scan.submit`` sends scans, ``results.read``
    reads scans and evaluation results as a viewer can, ``scans.manage`` renames and deletes
    scans. Sending scans only by default."""


class AgentKeyOut(BaseModel):
    """An agent key without its secret."""

    id: uuid.UUID
    name: str
    prefix: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    last_used_at: datetime | None
    last_used_ip: str | None
    created_by: uuid.UUID | None
    scopes: list[AgentKeyScope]
    """What the key may do on its project."""

    @classmethod
    def of(cls, key: AgentKey) -> AgentKeyOut:
        """Build from a row; the hash is never included."""
        return cls(
            id=key.id,
            name=key.name,
            prefix=key.prefix,
            created_at=key.created_at,
            expires_at=key.expires_at,
            revoked_at=key.revoked_at,
            last_used_at=key.last_used_at,
            last_used_ip=key.last_used_ip,
            created_by=key.created_by,
            scopes=_scopes(key.scopes),
        )


def _scopes(names: list[str]) -> list[AgentKeyScope]:
    """Return the known scopes of a stored key, sorted; unknown names are left out."""
    known = {s.value for s in AgentKeyScope}
    return [AgentKeyScope(n) for n in sorted(set(names)) if n in known]


class AgentKeyCreatedOut(BaseModel):
    """A new key. ``token`` is shown only in this response; store it now."""

    key: AgentKeyOut
    token: str


class WhoAmIOut(BaseModel):
    """The project the calling agent key acts on, and what it may do there."""

    project_id: uuid.UUID
    project_name: str
    key_id: uuid.UUID
    key_name: str
    expires_at: datetime
    scopes: list[AgentKeyScope]


@router.get("/projects/{project_id}/agent-keys", summary="List agent keys")
async def list_keys(project_id: uuid.UUID, ctx: Context) -> list[AgentKeyOut]:
    """Return the project's keys. Secrets are never returned."""
    return [AgentKeyOut.of(k) for k in await ProjectService(ctx).list_keys(project_id)]


@router.post("/projects/{project_id}/agent-keys", status_code=201, summary="Create an agent key")
async def create_key(project_id: uuid.UUID, body: AgentKeyIn, ctx: Context) -> AgentKeyCreatedOut:
    """Create a key. The plaintext is in this response only.

    ``scopes`` decides what the key may do on this project; a key without ``results.read``
    gets 403 on every read endpoint of its project.
    """
    token, key = await ProjectService(ctx).create_key(
        project_id, body.name, body.expires_in_days, body.scopes
    )
    return AgentKeyCreatedOut(key=AgentKeyOut.of(key), token=token)


@router.delete(
    "/projects/{project_id}/agent-keys/{key_id}", status_code=204, summary="Revoke an agent key"
)
async def revoke_key(project_id: uuid.UUID, key_id: uuid.UUID, ctx: Context) -> Response:
    """Revoke a key; requests with it fail from now on."""
    await ProjectService(ctx).revoke_key(project_id, key_id)
    return Response(status_code=204)


@router.get("/agent/whoami", summary="Describe the calling agent key")
async def whoami(principal: PrincipalDep, db: DbSession) -> WhoAmIOut:
    """Return the project and expiry of the agent key that made the request."""
    if principal.kind != "agent_key" or principal.agent_key_id is None:
        raise ForbiddenProblem("Only agent keys can call this endpoint.")
    key = await AgentKeyRepository(db).get(principal.agent_key_id)
    project = await ProjectRepository(db).get(key.project_id) if key else None
    if key is None or project is None:  # pragma: no cover - deleted mid-request
        raise UnauthorizedProblem("The agent key is not valid.")
    return WhoAmIOut(
        project_id=project.id,
        project_name=project.name,
        key_id=key.id,
        key_name=key.name,
        expires_at=key.expires_at,
        scopes=_scopes(key.scopes),
    )
