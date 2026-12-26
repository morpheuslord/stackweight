"""Definition sets: versioned load definitions per project, and validation without saving."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Final

from fastapi import APIRouter, Header, Path
from pydantic import BaseModel, Field

from stackweight.load.definitions import Diagnostic
from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.schemas import Name, StrictModel
from stackweight_server.db.models import DefinitionSetVersion
from stackweight_server.services.definitions import (
    DefinitionService,
    DefinitionSetState,
    stored_warnings,
)
from stackweight_server.services.scenarios import parse_if_match

router = APIRouter(tags=["definitions"])

SourceYaml = Annotated[str, Field(min_length=1, description="The definition set as YAML.")]
VersionMessage = Annotated[
    str | None, Field(max_length=500, description="What changed, shown in the load versions.")
]
_INVALID: Final[dict[int | str, dict[str, Any]]] = {
    413: {"description": "The source is larger than MAX_DEFINITIONS_BYTES"},
    422: {
        "description": (
            "The body is not valid, or the definitions have errors: the problem's "
            "`diagnostics` lists each one with its level, path and message"
        )
    },
}


class DefinitionSetCreateIn(StrictModel):
    """A new definition set and the YAML of its first version."""

    name: Name
    source_yaml: SourceYaml
    message: VersionMessage = None


class DefinitionSetPutIn(StrictModel):
    """The YAML of the next version, and optionally a new name."""

    source_yaml: SourceYaml
    name: Name | None = None
    message: VersionMessage = None


class DefinitionValidateIn(StrictModel):
    """Definitions to check without saving; with ``scan_id`` targets are checked too."""

    source_yaml: SourceYaml
    scan_id: uuid.UUID | None = None


class DefinitionVersionSummary(BaseModel):
    """One saved version, without its source."""

    id: uuid.UUID
    version: int
    created_at: datetime
    created_by: uuid.UUID | None
    message: str | None = None


class DefinitionVersionOut(DefinitionVersionSummary):
    """One saved version with its YAML and the warnings found when it was saved."""

    set_id: uuid.UUID
    source_yaml: str
    warnings: list[Diagnostic]

    @classmethod
    def of(cls, version: DefinitionSetVersion) -> DefinitionVersionOut:
        """Build from a row."""
        return cls(
            id=version.id,
            set_id=version.set_id,
            version=version.version,
            created_at=version.created_at,
            created_by=version.created_by,
            message=version.message,
            source_yaml=version.source_yaml,
            warnings=stored_warnings(version),
        )


class DefinitionSetOut(BaseModel):
    """A definition set: its newest version in full and a list of every version."""

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    created_at: datetime
    updated_at: datetime
    latest: DefinitionVersionOut | None
    versions: list[DefinitionVersionSummary]

    @classmethod
    def of(cls, state: DefinitionSetState) -> DefinitionSetOut:
        """Build from a set and its versions."""
        latest = state.latest
        return cls(
            id=state.dset.id,
            project_id=state.dset.project_id,
            name=state.dset.name,
            created_at=state.dset.created_at,
            updated_at=state.dset.updated_at,
            latest=DefinitionVersionOut.of(latest) if latest is not None else None,
            versions=[
                DefinitionVersionSummary(
                    id=v.id,
                    version=v.version,
                    created_at=v.created_at,
                    created_by=v.created_by,
                    message=v.message,
                )
                for v in state.versions
            ],
        )


class DefinitionValidationOut(BaseModel):
    """The outcome of validating definitions without saving them."""

    valid: bool
    diagnostics: list[Diagnostic]


@router.get("/projects/{project_id}/definition-sets", summary="List definition sets")
async def list_definition_sets(project_id: uuid.UUID, ctx: Context) -> list[DefinitionSetOut]:
    """Return the project's definition sets by name."""
    states = await DefinitionService(ctx).list_for_project(project_id)
    return [DefinitionSetOut.of(s) for s in states]


@router.post(
    "/projects/{project_id}/definition-sets",
    status_code=201,
    summary="Create a definition set",
    responses={409: {"description": "The name is taken"}, **_INVALID},
)
async def create_definition_set(
    project_id: uuid.UUID, body: DefinitionSetCreateIn, ctx: Context
) -> DefinitionSetOut:
    """Compile the YAML and store it as version 1 of a new set."""
    state = await DefinitionService(ctx).create(
        project_id, body.name, body.source_yaml, body.message
    )
    return DefinitionSetOut.of(state)


@router.post(
    "/definition-sets/validate",
    summary="Validate definitions without saving",
    responses={413: _INVALID[413]},
)
async def validate_definitions(body: DefinitionValidateIn, ctx: Context) -> DefinitionValidationOut:
    """Compile the YAML and return every error and warning; nothing is stored.

    With ``scan_id``, relation targets that match no resource of that scan are warnings.
    """
    result = await DefinitionService(ctx).validate(body.source_yaml, body.scan_id)
    return DefinitionValidationOut(valid=result.valid, diagnostics=result.diagnostics)


@router.get("/definition-sets/{set_id}", summary="Get a definition set")
async def get_definition_set(set_id: uuid.UUID, ctx: Context) -> DefinitionSetOut:
    """Return a definition set with its newest version."""
    return DefinitionSetOut.of(await DefinitionService(ctx).get(set_id))


@router.put(
    "/definition-sets/{set_id}",
    summary="Save a new version of a definition set",
    responses={409: {"description": "Not the newest version, or a taken name"}, **_INVALID},
)
async def put_definition_set(
    set_id: uuid.UUID,
    body: DefinitionSetPutIn,
    ctx: Context,
    if_match: Annotated[
        str | None, Header(description='The version that was edited, as "3".')
    ] = None,
) -> DefinitionSetOut:
    """Compile the YAML and store it as the next version; earlier versions are kept.

    With ``If-Match`` it is stored only when the version it names is still the newest one
    (``latest``), so that nobody undoes what somebody else saved meanwhile without knowing.
    """
    state = await DefinitionService(ctx).put(
        set_id,
        body.source_yaml,
        body.name,
        body.message,
        edited=parse_if_match(if_match, "definition set") if if_match is not None else None,
    )
    return DefinitionSetOut.of(state)


@router.get(
    "/definition-sets/{set_id}/versions/{version}", summary="Get a version of a definition set"
)
async def get_definition_version(
    set_id: uuid.UUID, version: Annotated[int, Path(ge=1)], ctx: Context
) -> DefinitionVersionOut:
    """Return one saved version with its YAML."""
    return DefinitionVersionOut.of(await DefinitionService(ctx).get_version(set_id, version))
