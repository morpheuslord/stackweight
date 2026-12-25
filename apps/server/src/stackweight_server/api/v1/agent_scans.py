"""What the agent needs beside pushing: figures before it, and a scan's content to pull."""

from __future__ import annotations

import uuid
from typing import Any, Final

from fastapi import APIRouter, Request
from pydantic import BaseModel

from stackweight.history.figures import Figures
from stackweight.models.parsed_stack import ParsedStack
from stackweight_server.api.v1.deps import Context
from stackweight_server.services.previews import PreviewService
from stackweight_server.services.scans import ScanService

router = APIRouter(tags=["scans"])

_BODY: Final[dict[str, Any]] = {
    "requestBody": {
        "required": True,
        "description": (
            "Gzip-compressed JSON, as a push in bundle format 2. Of its fields, `stack`, "
            "`load_yaml`, `branch` and `parent` are used."
        ),
        "content": {"application/gzip": {"schema": {"type": "string", "format": "binary"}}},
    }
}


class PreviewOut(BaseModel):
    """The figures of a push that is not saved, beside those of the scan it would follow."""

    before: Figures | None
    """The scan it would follow: its ``parent``, or the newest one of its branch."""
    after: Figures


class ScanContentOut(BaseModel):
    """What a scan holds, as the agent that pushed it sent it."""

    stack: ParsedStack
    load_yaml: str | None
    """The load definition it was worked out with."""


@router.post(
    "/projects/{project_id}/scans/preview",
    summary="Work out a push without saving it",
    openapi_extra=_BODY,
    responses={
        413: {"description": "The payload is too large"},
        429: {"description": "Too many comparisons this hour"},
    },
)
async def preview(project_id: uuid.UUID, request: Request, ctx: Context) -> PreviewOut:
    """Return what a system would cost and hold under the project's prices and settings.

    Nothing is saved. An agent key needs the ``results.read`` scope.
    """
    before, after = await PreviewService(ctx).preview(
        project_id, request.stream(), request.headers.get("content-length")
    )
    return PreviewOut(before=before, after=after)


@router.get("/scans/{scan_id}/content", summary="Get what a scan holds")
async def content(scan_id: uuid.UUID, ctx: Context) -> ScanContentOut:
    """Return a scan's parsed stack and load definition, for ``stackweight pull``.

    There is no code in it. An agent key needs the ``results.read`` scope.
    """
    scan = await ScanService(ctx).get(scan_id)
    found = await PreviewService(ctx).content(scan_id, scan)
    return ScanContentOut(stack=found.stack, load_yaml=found.load_yaml)
