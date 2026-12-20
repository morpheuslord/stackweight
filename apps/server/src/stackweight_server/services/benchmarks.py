"""Benchmarks: the shipped library, a project's imported results and the layering of both.

A project's ``user_measured`` entries override library entries for resources they match
(design section 10.3). Imports read pgbench, sysbench, k6 and JMeter output with the core
importers; the same run imported twice gives the same entry ids, so a repeated import
replaces the earlier entries instead of adding copies.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Final, Literal

from sqlalchemy import delete

from stackweight.benchmarks.importers import (
    BenchmarkImportError,
    parse_jmeter_csv,
    parse_k6_summary,
    parse_pgbench,
    parse_sysbench,
)
from stackweight.benchmarks.model import BenchmarkEntry
from stackweight.load.operations import Dimension
from stackweight.models.values import JSONValue
from stackweight_server.db.models import BenchmarkEntry as BenchmarkRow
from stackweight_server.db.models.enums import BenchmarkScope
from stackweight_server.evaluation.evaluator import EvaluationInputError
from stackweight_server.evaluation.inputs import core_entry, entry_columns
from stackweight_server.jobs.runtime import builtin_benchmarks
from stackweight_server.problems import (
    NotFoundProblem,
    PayloadTooLargeProblem,
    UnprocessableProblem,
)
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.load import BenchmarkRepository
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.projects import ProjectService

type Tool = Literal["pgbench", "sysbench", "k6", "jmeter"]
type Importer = Callable[[str, Mapping[str, JSONValue], date], list[BenchmarkEntry]]

IMPORTERS: Final[dict[str, Importer]] = {
    "pgbench": parse_pgbench,
    "sysbench": parse_sysbench,
    "k6": parse_k6_summary,
    "jmeter": parse_jmeter_csv,
}
MAX_MATCH_KEYS: Final = 20


@dataclass(frozen=True, slots=True)
class LayeredEntry:
    """A benchmark entry as one project sees it.

    Attributes:
        entry: The entry.
        scope: ``project`` for the project's own results, ``library`` for shipped entries.
        shadowed: For library entries, whether a project entry applies to every resource
            this entry applies to, so the library figure is never used in this project.
    """

    entry: BenchmarkEntry
    scope: Literal["library", "project"]
    shadowed: bool = False


def _filtered(
    entries: Sequence[BenchmarkEntry], type_: str | None, dimension: Dimension | None
) -> list[BenchmarkEntry]:
    return [
        e
        for e in entries
        if (type_ is None or e.match.get("type") == type_)
        and (dimension is None or e.dimension is dimension)
    ]


def _covers(project: BenchmarkEntry, library: BenchmarkEntry) -> bool:
    """Whether ``project`` matches every resource ``library`` matches, on the same dimension."""
    if project.dimension is not library.dimension:
        return False
    return all(library.match.get(k) == v for k, v in project.match.items())


def layered(
    project: Sequence[BenchmarkEntry], library: Sequence[BenchmarkEntry]
) -> list[LayeredEntry]:
    """Return the project's entries, then the library's, marking shadowed library entries."""
    out = [LayeredEntry(e, "project") for e in project]
    out += [
        LayeredEntry(e, "library", shadowed=any(_covers(p, e) for p in project)) for e in library
    ]
    return out


def parse_match(raw: str) -> dict[str, JSONValue]:
    """Read the ``match`` form field: a JSON object of scalar values.

    Raises:
        UnprocessableProblem: It is not such an object.
    """
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise UnprocessableProblem("match must be a JSON object.") from exc
    if not isinstance(value, dict) or not value or len(value) > MAX_MATCH_KEYS:
        raise UnprocessableProblem(
            f"match must be a JSON object with 1 to {MAX_MATCH_KEYS} keys, such as "
            '{"provider": "aws", "type": "aws_db_instance", "instance_class": "db.r6g.large"}.'
        )
    for key, item in value.items():
        if not isinstance(item, str | int | float | bool) or len(key) > 200:
            raise UnprocessableProblem(f"match.{key[:200]} must be a string, number or boolean.")
    return value


class BenchmarkService:
    """Benchmark endpoints. Every method checks permissions first.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and its repositories."""
        self.ctx = ctx
        self.repo = BenchmarkRepository(ctx.db)
        self.projects = ProjectService(ctx)

    def library(self, type_: str | None, dimension: Dimension | None) -> list[BenchmarkEntry]:
        """Return the shipped library entries, filtered by resource type and dimension."""
        _ = self.ctx.user_id
        return sorted(_filtered(builtin_benchmarks().entries, type_, dimension), key=lambda e: e.id)

    async def _project_entries(self, project_id: uuid.UUID) -> list[BenchmarkEntry]:
        out = []
        for row in await self.repo.list_for_project(project_id):
            try:
                out.append(core_entry(row))
            except EvaluationInputError:
                continue
        return out

    async def for_project(
        self, project_id: uuid.UUID, type_: str | None, dimension: Dimension | None
    ) -> list[LayeredEntry]:
        """Return the project's results layered over the library."""
        await self.projects.require(project_id, Permission.PROJECT_READ)
        own = _filtered(await self._project_entries(project_id), type_, dimension)
        return layered(own, self.library(type_, dimension))

    async def import_results(
        self,
        project_id: uuid.UUID,
        tool: Tool,
        data: bytes,
        match_json: str,
        retrieved: date | None,
    ) -> list[BenchmarkEntry]:
        """Read a tool's output and store its figures as the project's entries.

        Raises:
            PayloadTooLargeProblem: The file is over ``max_benchmark_import_bytes``.
            UnprocessableProblem: The file or ``match_json`` cannot be read.
        """
        project = await self.projects.require(project_id, Permission.BENCHMARKS_IMPORT)
        match = parse_match(match_json)
        limit = self.ctx.services.settings.max_benchmark_import_bytes
        if len(data) > limit:
            raise PayloadTooLargeProblem(
                f"The file is larger than the limit of {limit} bytes.",
                extra={"code": "payload_too_large", "limit_bytes": limit},
            )
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UnprocessableProblem("The file is not UTF-8 text.") from exc
        day = retrieved or datetime.now(UTC).date()
        try:
            entries = await asyncio.to_thread(IMPORTERS[tool], text, match, day)
        except BenchmarkImportError as exc:
            raise UnprocessableProblem(
                f"The {tool} output could not be read: {exc}", extra={"code": "import_failed"}
            ) from exc
        ids = [e.id for e in entries]
        await self.ctx.db.execute(
            delete(BenchmarkRow).where(
                BenchmarkRow.project_id == project_id, BenchmarkRow.entry_id.in_(ids)
            )
        )
        for entry in entries:
            await self.repo.add(
                scope=BenchmarkScope.PROJECT, project_id=project_id, **entry_columns(entry)
            )
        await self.ctx.audit(
            "benchmarks.imported",
            "project",
            project_id,
            org_id=project.org_id,
            data={"tool": tool, "entries": ids},
        )
        await self.ctx.commit()
        return entries

    async def delete(self, project_id: uuid.UUID, entry_id: str) -> None:
        """Remove one of the project's imported entries.

        Raises:
            NotFoundProblem: The project has no entry with this id.
        """
        project = await self.projects.require(project_id, Permission.BENCHMARKS_IMPORT)
        result = await self.ctx.db.execute(
            delete(BenchmarkRow).where(
                BenchmarkRow.project_id == project_id,
                BenchmarkRow.scope == BenchmarkScope.PROJECT,
                BenchmarkRow.entry_id == entry_id,
            )
        )
        if result.rowcount == 0:  # type: ignore[attr-defined]
            raise NotFoundProblem("The project has no benchmark entry with this id.")
        await self.ctx.audit(
            "benchmarks.deleted",
            "project",
            project_id,
            org_id=project.org_id,
            data={"entry": entry_id},
        )
        await self.ctx.commit()
