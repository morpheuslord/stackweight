"""How a project signs in to its clouds, and what the clouds read about this server."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field, SecretStr

from stackweight.security.sign_in import Cloud, SignInDetails
from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.schemas import StrictModel
from stackweight_server.api.v1.security import Environment
from stackweight_server.auth.deps import DbSession, Services
from stackweight_server.cloud_identity.issuer import CloudIdentity
from stackweight_server.cloud_identity.kept import details_of
from stackweight_server.db.models import CloudSignIn
from stackweight_server.problems import NotFoundProblem
from stackweight_server.services.cloud_sign_ins import (
    CloudSignInService,
    Entered,
    SignIns,
)

router = APIRouter(tags=["security map"])

_REMEMBER = "public, max-age=300"


class CloudSignInIn(StrictModel):
    """A way to sign in to a cloud."""

    details: Entered
    secret: Annotated[SecretStr | None, Field(max_length=20_000)] = None
    """The secret access key, the client secret, or the whole key file of Google Cloud. Left out,
    the one from before stays when it belongs to the same key. The ways with OIDC have none."""


class CloudSignInOut(BaseModel):
    """A sign-in, without what is secret about it."""

    cloud: Cloud
    details: SignInDetails
    updated_at: datetime
    last_used_at: datetime | None
    """When a scan used it last."""

    @classmethod
    def of(cls, row: CloudSignIn) -> CloudSignInOut:
        """Build from a row; the key is never included."""
        details = details_of(row)
        return cls(
            cloud=details.cloud,
            details=details,
            updated_at=row.updated_at,
            last_used_at=row.last_used_at,
        )


class CloudSignInsOut(BaseModel):
    """The sign-ins of an environment, and what a cloud has to be told for OIDC."""

    environment: str
    sign_ins: list[CloudSignInOut]
    issuer: str
    """The address of this server that a cloud is to trust."""
    subject: str
    """Who a token speaks for: this project, and its environment."""
    oidc_problem: str | None
    """Why no cloud can trust this server's address; null when nothing speaks against it."""
    commands: dict[Cloud, str]
    """What to run once in each cloud's own shell."""

    @classmethod
    def of(cls, found: SignIns) -> CloudSignInsOut:
        """Build from what the service found."""
        return cls(
            environment=found.environment,
            sign_ins=[CloudSignInOut.of(row) for row in found.rows],
            issuer=found.issuer,
            subject=found.subject,
            oidc_problem=found.problem,
            commands=found.commands,
        )


@router.get("/projects/{project_id}/cloud-sign-ins", summary="Get how the clouds are signed in to")
async def show(
    project_id: uuid.UUID, ctx: Context, environment: Environment = None
) -> CloudSignInsOut:
    """Return the sign-ins without their keys. For maintainers who signed in as a person."""
    return CloudSignInsOut.of(await CloudSignInService(ctx).show(project_id, environment))


@router.put("/projects/{project_id}/cloud-sign-ins", summary="Set how a cloud is signed in to")
async def save(
    project_id: uuid.UUID, body: CloudSignInIn, ctx: Context, environment: Environment = None
) -> CloudSignInOut:
    """Keep a sign-in in place of the one before for the same cloud and environment.

    A key is sealed with ``SECRET_KEY_ENCRYPTION``, and no answer has it in it.
    """
    service = CloudSignInService(ctx)
    return CloudSignInOut.of(await service.save(project_id, environment, body.details, body.secret))


@router.delete(
    "/projects/{project_id}/cloud-sign-ins/{cloud}",
    status_code=204,
    summary="Forget how a cloud is signed in to",
)
async def remove(
    project_id: uuid.UUID, cloud: Cloud, ctx: Context, environment: Environment = None
) -> Response:
    """Forget the sign-in and its key. What the cloud trusts is to be removed there."""
    await CloudSignInService(ctx).remove(project_id, environment, cloud)
    return Response(status_code=204)


# -- for the clouds --------------------------------------------------------------------------------


def _identity(services: Services, db: DbSession) -> CloudIdentity:
    identity = CloudIdentity(db, services.secret_box, services.settings)
    if identity.problem is not None:
        raise NotFoundProblem("This server signs in to no cloud.")
    return identity


@router.get(
    "/cloud-identity/.well-known/openid-configuration",
    summary="Describe this server to a cloud that trusts it",
)
async def discovery(services: Services, db: DbSession, response: Response) -> dict[str, Any]:
    """Return the OpenID Connect discovery document. Clouds read it; it has no secret in it."""
    response.headers["Cache-Control"] = _REMEMBER
    return _identity(services, db).discovery()


@router.get("/cloud-identity/keys", summary="Get the keys that clouds check a sign-in with")
async def keys(services: Services, db: DbSession, response: Response) -> dict[str, Any]:
    """Return the public keys as a JSON Web Key Set."""
    response.headers["Cache-Control"] = _REMEMBER
    return {"keys": await _identity(services, db).published()}
