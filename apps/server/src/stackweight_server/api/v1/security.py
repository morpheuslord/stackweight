"""The security map of the running cloud, and the scans behind it."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Final

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field, StringConstraints

from stackweight.security import SecurityMap
from stackweight.security.model import Accepted
from stackweight.security.sign_in import SignInDetails
from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.schemas import StrictModel
from stackweight_server.db.models import CloudReading, CloudScan
from stackweight_server.db.models.enums import CloudScanStatus
from stackweight_server.problems import ConflictProblem, ForbiddenProblem
from stackweight_server.project_settings import CloudSecurity
from stackweight_server.rbac.permissions import AgentKeyScope, Permission
from stackweight_server.services import cloud_scans
from stackweight_server.services.cloud_sign_ins import CloudSignInService
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.security import SecurityService

router = APIRouter(tags=["security map"])

_BODY: Final[dict[str, Any]] = {
    "requestBody": {
        "required": True,
        "description": "Gzip-compressed JSON, as `stackweight security --save` writes it.",
        "content": {"application/gzip": {"schema": {"type": "string", "format": "binary"}}},
    }
}

Environment = Annotated[
    str | None,
    Query(
        max_length=100,
        description="The environment, such as prod. Left out or empty, it is about the reading for "
        "every environment that has none of its own.",
    ),
]
Account = Annotated[str, StringConstraints(min_length=1, max_length=300)]


class CloudScanOut(BaseModel):
    """One reading of the running cloud, from being asked for to its end."""

    id: uuid.UUID
    status: CloudScanStatus
    environment: str
    """The environment it reads; empty for every one that has no reading of its own."""
    scheduled: bool
    clouds: list[str]
    regions: list[str]
    """Empty when the scanner chooses."""
    depth: str
    attempt: int
    step: str | None
    """What it is doing now, in words."""
    done: int | None
    """How far it is, in percent; null when nobody can tell."""
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

    @classmethod
    def of(cls, scan: CloudScan) -> CloudScanOut:
        """Build from a row."""
        return cls(
            id=scan.id,
            status=scan.status,
            environment=scan.environment,
            scheduled=scan.scheduled,
            clouds=scan.scope.get("clouds", []),
            regions=scan.scope.get("regions", []),
            depth=scan.scope.get("depth", "map"),
            attempt=scan.attempt,
            step=scan.step,
            done=scan.done,
            error=scan.error,
            created_at=scan.created_at,
            started_at=scan.started_at,
            finished_at=scan.finished_at,
        )


class CloudReadingOut(BaseModel):
    """The newest good reading, which the map shows."""

    read_at: datetime
    scan_id: uuid.UUID | None
    """The scan that made it; null when it was sent from a terminal."""
    environment: str
    """The environment it is of; empty for every one that has no reading of its own."""

    @classmethod
    def of(cls, reading: CloudReading) -> CloudReadingOut:
        """Build from a row."""
        return cls(
            read_at=reading.read_at, scan_id=reading.scan_id, environment=reading.environment
        )


class CloudReadingKept(CloudReadingOut):
    """What was sent, with what the terminal has to know of the project."""

    accepted: list[Accepted]
    """The problems that people leave as they are in the web app."""


class SecurityStateOut(BaseModel):
    """Where a project's security map stands."""

    settings: CloudSecurity
    scanner_connected: bool
    """Whether a scanner of this environment asked for work in the last two minutes."""
    scanner_seen_at: datetime | None
    scan: CloudScanOut | None
    """The newest scan, whatever became of it."""
    reading: CloudReadingOut | None
    environment: str
    """What a scan asked for here reads: the environment that was asked about when it has a reading
    or a scanner or a sign-in of its own, otherwise empty."""
    signed_in: list[str]
    """The clouds that such a scan reads with a sign-in of the project, and not of the scanner."""


@router.get("/projects/{project_id}/security", summary="Get the state of the security map")
async def state(
    project_id: uuid.UUID, ctx: Context, environment: Environment = None
) -> SecurityStateOut:
    """Return whether the map is on, whether a scanner is connected, and how the last scan went.

    An environment without a reading of its own gets the general one; ``reading.environment`` says
    which it is.
    """
    found = await SecurityService(ctx).state(project_id, environment)
    return SecurityStateOut(
        settings=found.settings,
        scanner_connected=found.scanner_connected,
        scanner_seen_at=found.scanner_seen_at,
        scan=CloudScanOut.of(found.scan) if found.scan is not None else None,
        reading=CloudReadingOut.of(found.reading) if found.reading is not None else None,
        environment=found.environment,
        signed_in=found.signed_in,
    )


@router.get("/projects/{project_id}/security/scans", summary="List the scans of the cloud")
async def scans(project_id: uuid.UUID, ctx: Context) -> list[CloudScanOut]:
    """Return the 20 newest."""
    return [CloudScanOut.of(s) for s in await SecurityService(ctx).scans(project_id)]


@router.post(
    "/projects/{project_id}/security/scans",
    status_code=202,
    summary="Read the running cloud",
    responses={409: {"description": "Off, no scanner, nothing to read, or one runs already"}},
)
async def start(
    project_id: uuid.UUID, ctx: Context, environment: Environment = None
) -> CloudScanOut:
    """Ask for a scan and return at once. The scanner takes it within seconds.

    The map keeps showing the reading before until this one is complete.
    """
    return CloudScanOut.of(await SecurityService(ctx).start(project_id, environment))


@router.post(
    "/projects/{project_id}/security/scans/{cloud_scan_id}/cancel",
    summary="Cancel a scan of the cloud",
)
async def cancel(project_id: uuid.UUID, cloud_scan_id: uuid.UUID, ctx: Context) -> CloudScanOut:
    """Stop a scan that waits or runs. One that is over stays as it is."""
    return CloudScanOut.of(await SecurityService(ctx).cancel(project_id, cloud_scan_id))


@router.put(
    "/projects/{project_id}/live-cloud",
    summary="Send a reading of the running cloud",
    openapi_extra=_BODY,
    responses={
        409: {"description": "The security map is off for this project"},
        413: {"description": "The payload is too large"},
    },
)
async def store(
    project_id: uuid.UUID, request: Request, ctx: Context, environment: Environment = None
) -> CloudReadingKept:
    """Keep a reading made with ``stackweight security``, in place of the one before.

    Each environment keeps one of its own.

    For agent keys with the ``scan.submit`` scope.
    """
    reading, accepted = await SecurityService(ctx).store(
        project_id, request.stream(), request.headers.get("content-length"), environment
    )
    return CloudReadingKept(**CloudReadingOut.of(reading).model_dump(), accepted=accepted)


@router.delete(
    "/projects/{project_id}/live-cloud", status_code=204, summary="Delete the readings of the cloud"
)
async def forget(project_id: uuid.UUID, ctx: Context) -> Response:
    """Delete what was read of the running cloud, for every environment, and cancel its scans."""
    await SecurityService(ctx).forget(project_id)
    return Response(status_code=204)


@router.get(
    "/scans/{scan_id}/security",
    summary="Get the security map",
    responses={409: {"description": "The security map is off for this project"}},
)
async def security(scan_id: uuid.UUID, ctx: Context) -> SecurityMap:
    """Return the running cloud over the code of a scan: what is open, what differs, what to do.

    It is the reading of the environment that the code was read for, or the general one.
    """
    return await SecurityService(ctx).map(scan_id)


# -- the scanner -----------------------------------------------------------------------------------


class ClaimIn(StrictModel):
    """What a scanner says when it asks for work."""

    accounts: Annotated[list[Account], Field(max_length=100)] = Field(default_factory=list)
    """The accounts it is signed in to, so that no two scans read one at the same time."""
    new: bool = False
    """Whether it has just started, and knows nothing of what it did before."""
    environment: Annotated[str, StringConstraints(max_length=100)] = ""
    """The environment it reads. It gets scans of this one only; empty for the general ones."""


class ClaimOut(BaseModel):
    """A scan to do."""

    id: uuid.UUID
    clouds: list[str]
    regions: list[str]
    clusters: bool
    depth: str
    sign_ins: list[str] = Field(default_factory=list)
    """The clouds to ask for a sign-in for; the scanner's own does not count there."""
    own: bool = True
    """Whether the scanner may read the other clouds with its own sign-in."""


class SignInOut(BaseModel):
    """A sign-in for one scan."""

    details: SignInDetails
    secret: str
    """A token of this server for the ways with OIDC, otherwise the key."""


class ProgressIn(StrictModel):
    """How far a scan is."""

    step: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    done: Annotated[int, Field(ge=0, le=100)] | None = None


class ProgressOut(BaseModel):
    """Whether to go on with it: not after it was cancelled."""

    go_on: bool


class FailedIn(StrictModel):
    """Why a scan did not work."""

    error: Annotated[str, StringConstraints(min_length=1, max_length=4000)]


async def _scanner(
    ctx: ServiceContext, environment: str = "", *, sign_ins: bool = False
) -> cloud_scans.Worker:
    """Return who asks: a scanner with a key of a project, or with one for every project."""
    who = ctx.principal
    for_all = who.agent_project_id is None and who.on_behalf_of is None
    if who.agent_key_id is None or (who.agent_project_id is None and not for_all):
        raise ForbiddenProblem("Only a key with the scope security.scan can do this.")
    if who.agent_project_id is not None:
        await ctx.authorizer.require_project(who, who.agent_project_id, Permission.SECURITY_SCAN)
    elif AgentKeyScope.SECURITY_SCAN.value not in who.agent_scopes:  # pragma: no cover
        raise ForbiddenProblem("Only a key with the scope security.scan can do this.")
    return cloud_scans.Worker(who.agent_key_id, who.agent_project_id, environment, sign_ins)


@router.post(
    "/scanner/claim",
    summary="Take the next scan",
    response_model=ClaimOut,
    responses={204: {"description": "There is nothing to do"}},
)
async def claim(
    body: ClaimIn,
    ctx: Context,
    sign_ins: Annotated[
        bool, Query(description="Whether the scanner can use a sign-in from the server.")
    ] = False,
) -> ClaimOut | Response:
    """Hand a waiting scan to the scanner. For keys with the scope ``security.scan``.

    A project's key gets the scans of its project, and a key for every project those of all
    projects that have a sign-in of their own.
    """
    environment = cloud_scans.environment_of(body.environment)
    worker = await _scanner(ctx, environment, sign_ins=sign_ins)
    work = await cloud_scans.claim(ctx.db, worker, body.accounts, new=body.new)
    if work is None:
        return Response(status_code=204)
    return ClaimOut(id=work.scan.id, sign_ins=work.sign_ins, own=work.own, **work.scan.scope)


@router.post(
    "/scanner/scans/{cloud_scan_id}/sign-in",
    summary="Get the sign-ins for a scan",
    responses={409: {"description": "The scan is not running any more, or has no sign-in"}},
)
async def sign_in(cloud_scan_id: uuid.UUID, ctx: Context, response: Response) -> list[SignInOut]:
    """Return how the project signs in to its clouds, to the scanner that runs this scan.

    Nobody else gets it, and only while the scan runs. Tokens last 20 minutes; ask again for newer
    ones. Each scan that is given a sign-in is in the audit log.
    """
    worker = await _scanner(ctx)
    scan = await cloud_scans.of_worker(ctx.db, cloud_scan_id, worker)
    if scan.taken_by != worker.key_id or scan.status is not CloudScanStatus.RUNNING:
        raise ConflictProblem(
            "This scan is not running any more.", extra={"code": "scan_not_running"}
        )
    found = await CloudSignInService(ctx).hand_out(scan)
    response.headers["Cache-Control"] = "no-store"
    return [SignInOut(details=g.details, secret=g.secret.get_secret_value()) for g in found]


@router.post("/scanner/scans/{cloud_scan_id}/progress", summary="Say how far a scan is")
async def progress(cloud_scan_id: uuid.UUID, body: ProgressIn, ctx: Context) -> ProgressOut:
    """Note the progress; the answer says whether to go on."""
    worker = await _scanner(ctx)
    scan = await cloud_scans.of_worker(ctx.db, cloud_scan_id, worker)
    go_on = await cloud_scans.progress(ctx.db, scan, worker.key_id, body.step, body.done)
    return ProgressOut(go_on=go_on)


@router.put(
    "/scanner/scans/{cloud_scan_id}/result",
    status_code=204,
    summary="Send what a scan read",
    openapi_extra=_BODY,
    responses={
        409: {"description": "The scan was cancelled or given up"},
        413: {"description": "The payload is too large"},
    },
)
async def result(cloud_scan_id: uuid.UUID, request: Request, ctx: Context) -> Response:
    """Keep the reading and end the scan. Sending it twice does no harm."""
    worker = await _scanner(ctx)
    live = await SecurityService(ctx).received(
        request.stream(), request.headers.get("content-length")
    )
    scan = await cloud_scans.of_worker(ctx.db, cloud_scan_id, worker)
    await cloud_scans.finish(ctx.db, scan, worker.key_id, live)
    await ctx.commit()
    return Response(status_code=204)


@router.post(
    "/scanner/scans/{cloud_scan_id}/failed", status_code=204, summary="Say that a scan failed"
)
async def failed(cloud_scan_id: uuid.UUID, body: FailedIn, ctx: Context) -> Response:
    """End the scan with a reason. The reading before stays."""
    worker = await _scanner(ctx)
    scan = await cloud_scans.of_worker(ctx.db, cloud_scan_id, worker)
    if scan.taken_by == worker.key_id and scan.status is CloudScanStatus.RUNNING:
        cloud_scans.fail(scan, body.error)
    await ctx.commit()
    return Response(status_code=204)
