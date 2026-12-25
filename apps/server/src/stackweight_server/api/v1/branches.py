"""Changing the history: branches, merges, tags and bringing a version back."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Path, Query, Response
from pydantic import AfterValidator, ConfigDict, Field

from stackweight.history.model import Change
from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.history import BranchOut, TagOut
from stackweight_server.api.v1.scans import ScanOut
from stackweight_server.api.v1.schemas import StrictModel
from stackweight_server.history.refs import check_name
from stackweight_server.history.views import MergeConflictOut
from stackweight_server.services.branches import BranchService

router = APIRouter(tags=["history"])

RefName = Annotated[str, Field(min_length=1, max_length=100), AfterValidator(check_name)]
"""Letters, digits, ``.``, ``_``, ``-`` and ``/``; not only digits, so it is never a number."""
RefIn = Annotated[str, Field(min_length=1, max_length=200)]
Message = Annotated[str, Field(max_length=500)]
_TAKEN: Final[dict[int | str, dict[str, Any]]] = {409: {"description": "The name is taken"}}


class BranchCreateIn(StrictModel):
    """A new branch and the version it starts from."""

    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True)

    name: RefName
    start: RefIn = Field(alias="from")


class BranchPatchIn(StrictModel):
    """A new name, or a new state: ``closed`` puts it away, ``open`` brings it back."""

    name: RefName | None = None
    state: Literal["open", "closed"] | None = None


class MergeIn(StrictModel):
    """Which branch goes into which, and how conflicts are settled."""

    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True)

    source: RefIn = Field(alias="from")
    """The branch to merge."""
    into: RefIn = "main"
    message: Message = ""
    choices: Annotated[
        dict[Annotated[str, Field(max_length=100)], Literal["ours", "theirs"]],
        Field(max_length=200),
    ] = Field(default_factory=dict)
    """Per conflict ``key``: ``ours`` keeps what ``into`` has, ``theirs`` takes ``from``'s."""
    dry_run: bool = False
    """Only show the conflicts and what the merge would do; nothing is saved."""


class MergeOut(StrictModel):
    """What a merge does. ``scan`` is set once it is saved."""

    conflicts: list[MergeConflictOut]
    """What both sides changed and nobody has settled yet; empty when it can be saved."""
    change: Change | None
    """With ``dry_run``, what it would do to ``into``; null while there are conflicts."""
    scan: ScanOut | None


class TagIn(StrictModel):
    """The version a tag names."""

    scan: RefIn


class RestoreIn(StrictModel):
    """The version to bring back."""

    scan: RefIn
    message: Message = ""
    branch: RefIn = "main"
    """The branch that gets it as its next scan."""


@router.post(
    "/projects/{project_id}/branches", status_code=201, summary="Start a branch", responses=_TAKEN
)
async def create_branch(project_id: uuid.UUID, body: BranchCreateIn, ctx: Context) -> BranchOut:
    """Start a branch from any version (``history.write``)."""
    return BranchOut.of(await BranchService(ctx).create(project_id, body.name, body.start))


@router.patch("/branches/{branch_id}", summary="Rename, close or open a branch", responses=_TAKEN)
async def patch_branch(branch_id: uuid.UUID, body: BranchPatchIn, ctx: Context) -> BranchOut:
    """Change a branch (``history.write``).

    A protected branch can only be renamed, by a maintainer.
    """
    return BranchOut.of(await BranchService(ctx).patch(branch_id, body.name, body.state))


@router.delete(
    "/branches/{branch_id}",
    status_code=204,
    summary="Delete a branch",
    responses={409: {"description": "It is protected, or it holds scans no other branch has"}},
)
async def delete_branch(
    branch_id: uuid.UUID,
    ctx: Context,
    force: Annotated[
        bool, Query(description="Delete it although no other branch has its scans.")
    ] = False,
) -> Response:
    """Delete a branch's name (``history.write``). Its scans are kept in every case."""
    await BranchService(ctx).delete(branch_id, force=force)
    return Response(status_code=204)


@router.post(
    "/projects/{project_id}/merges",
    summary="Merge a branch",
    responses={409: {"description": "Nothing to merge, or conflicts that nobody settled"}},
)
async def merge(project_id: uuid.UUID, body: MergeIn, ctx: Context) -> MergeOut:
    """Merge one branch into another, deployment by deployment (``history.write``).

    What only one side changed is taken. What both changed is a conflict until ``choices``
    names a side. With ``dry_run`` nothing is saved, and conflicts are not an error.
    """
    done = await BranchService(ctx).merge(
        project_id,
        body.source,
        body.into,
        message=body.message,
        choices=dict(body.choices),
        dry_run=body.dry_run,
    )
    return MergeOut(
        conflicts=done.conflicts,
        change=done.change,
        scan=ScanOut.of(done.scan, extras=done.extras) if done.scan is not None else None,
    )


@router.put("/projects/{project_id}/tags/{name}", summary="Tag a version")
async def put_tag(
    project_id: uuid.UUID,
    name: Annotated[RefName, Path()],
    body: TagIn,
    ctx: Context,
) -> TagOut:
    """Name a version, or move the name to another one (``history.write``).

    ``live`` marks the version running for real and needs ``project.settings.update``.
    """
    return TagOut.of(await BranchService(ctx).tag(project_id, name, body.scan))


@router.delete("/projects/{project_id}/tags/{name}", status_code=204, summary="Remove a tag")
async def delete_tag(
    project_id: uuid.UUID, name: Annotated[RefName, Path()], ctx: Context
) -> Response:
    """Remove a tag; the scan stays. ``live`` needs ``project.settings.update``."""
    await BranchService(ctx).untag(project_id, name)
    return Response(status_code=204)


@router.post("/projects/{project_id}/restores", status_code=202, summary="Bring a version back")
async def restore(project_id: uuid.UUID, body: RestoreIn, ctx: Context) -> ScanOut:
    """Make a new scan with the content of an earlier one (``history.write``).

    Nothing is deleted. It is priced with today's prices and load.
    """
    scan, extras = await BranchService(ctx).restore(
        project_id, body.scan, body.branch, message=body.message
    )
    return ScanOut.of(scan, extras=extras)
