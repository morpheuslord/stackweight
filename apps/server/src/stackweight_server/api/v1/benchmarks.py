"""Benchmarks: the shipped library, a project's results over it, and result imports."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Path, Query, Response, UploadFile
from pydantic import BaseModel, Field

from stackweight.benchmarks.model import BenchmarkEntry
from stackweight.load.operations import Dimension
from stackweight_server.api.v1.deps import Context
from stackweight_server.services.benchmarks import (
    BenchmarkService,
    LayeredEntry,
    Tool,
)

router = APIRouter(tags=["benchmarks"])

TypeFilter = Annotated[
    str | None, Query(alias="type", max_length=200, description="Resource type, as aws_instance")
]
DimensionFilter = Annotated[Dimension | None, Query(description="Capacity dimension")]


class ProjectBenchmarkOut(BaseModel):
    """A benchmark entry as a project sees it."""

    scope: Literal["library", "project"]
    shadowed: bool = Field(
        description="A project entry applies wherever this library entry applies."
    )
    entry: BenchmarkEntry

    @classmethod
    def of(cls, item: LayeredEntry) -> ProjectBenchmarkOut:
        """Build from a layered entry."""
        return cls(scope=item.scope, shadowed=item.shadowed, entry=item.entry)


class BenchmarkImportOut(BaseModel):
    """The entries an import stored."""

    tool: Tool
    entries: list[BenchmarkEntry]


@router.get("/benchmarks", summary="List the benchmark library")
async def list_library(
    ctx: Context, type_: TypeFilter = None, dimension: DimensionFilter = None
) -> list[BenchmarkEntry]:
    """Return the shipped benchmark entries with their sources."""
    return BenchmarkService(ctx).library(type_, dimension)


@router.get("/projects/{project_id}/benchmarks", summary="List a project's benchmarks")
async def list_project_benchmarks(
    project_id: uuid.UUID,
    ctx: Context,
    type_: TypeFilter = None,
    dimension: DimensionFilter = None,
) -> list[ProjectBenchmarkOut]:
    """Return the project's imported results first, then the library entries under them."""
    items = await BenchmarkService(ctx).for_project(project_id, type_, dimension)
    return [ProjectBenchmarkOut.of(i) for i in items]


@router.post(
    "/projects/{project_id}/benchmarks/import",
    status_code=201,
    summary="Import benchmark results",
    responses={
        413: {"description": "The file is larger than MAX_BENCHMARK_IMPORT_BYTES"},
        422: {"description": "The file or match cannot be read"},
    },
)
async def import_benchmarks(
    project_id: uuid.UUID,
    ctx: Context,
    file: Annotated[UploadFile, File(description="The tool's output")],
    tool: Annotated[Tool, Form()],
    match: Annotated[
        str,
        Form(
            max_length=4000,
            description=(
                'JSON object naming the tested configuration, as {"provider": "aws", '
                '"type": "aws_db_instance", "instance_class": "db.r6g.large"}'
            ),
        ),
    ],
    retrieved: Annotated[date | None, Form(description="Day of the run; today if omitted")] = None,
) -> BenchmarkImportOut:
    """Read pgbench or sysbench text, a k6 JSON summary or JMeter CSV as the project's results.

    The figures become ``user_measured`` entries that override the library for resources
    matching ``match``. Importing the same run again replaces its entries.
    """
    limit = ctx.services.settings.max_benchmark_import_bytes
    data = await file.read(limit + 1)
    entries = await BenchmarkService(ctx).import_results(project_id, tool, data, match, retrieved)
    return BenchmarkImportOut(tool=tool, entries=entries)


@router.delete(
    "/projects/{project_id}/benchmarks/{entry_id}",
    status_code=204,
    summary="Delete an imported benchmark entry",
)
async def delete_project_benchmark(
    project_id: uuid.UUID,
    entry_id: Annotated[str, Path(max_length=200)],
    ctx: Context,
) -> Response:
    """Remove one of the project's imported entries; library entries cannot be removed."""
    await BenchmarkService(ctx).delete(project_id, entry_id)
    return Response(status_code=204)
