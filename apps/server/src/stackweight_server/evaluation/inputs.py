"""Reading an evaluation's inputs from the database: definitions and project benchmarks.

The definition set version an evaluation uses is, in order: the one the scenario names, the
newest version of the project's default set (``default_definition_set_id`` in the project
settings), or the newest version of the project's only set. A project with no set is
evaluated for cost only.

Project benchmark entries are stored in ``benchmark_entries`` rows. The row's ``source``
column holds the entry's source reference together with its ``scope``, ``conditions`` and
``notes``, which have no columns of their own.
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any, Final

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight.benchmarks.model import BenchmarkEntry
from stackweight_server.db.models import BenchmarkEntry as BenchmarkRow
from stackweight_server.db.models import (
    DefinitionSetVersion,
    DeploymentSettings,
    Project,
    Scan,
)
from stackweight_server.evaluation.evaluator import EvaluationInputError, EvaluationInputs
from stackweight_server.evaluation.scenario import ScenarioSpec
from stackweight_server.project_settings import ProjectSettings
from stackweight_server.repositories.load import BenchmarkRepository, DefinitionRepository

_EXTRA: Final = ("scope", "conditions", "notes")


def entry_columns(entry: BenchmarkEntry) -> dict[str, Any]:
    """Return the ``benchmark_entries`` column values for a core entry."""
    source: dict[str, Any] = entry.source.model_dump(mode="json")
    source.update({key: getattr(entry, key) for key in _EXTRA})
    return {
        "entry_id": entry.id,
        "match": dict(entry.match),
        "dimension": entry.dimension.value,
        "capacity": Decimal(str(entry.capacity or 0)),
        "unit": entry.unit,
        "method": entry.method,
        "source": source,
    }


def core_entry(row: BenchmarkRow) -> BenchmarkEntry:
    """Rebuild the core entry kept in a row.

    Raises:
        EvaluationInputError: The stored row no longer validates.
    """
    source = dict(row.source)
    extra = {key: source.pop(key) for key in _EXTRA if key in source}
    try:
        return BenchmarkEntry.model_validate(
            {
                "id": row.entry_id,
                "match": row.match,
                "dimension": row.dimension,
                "capacity": float(row.capacity),
                "unit": row.unit,
                "method": row.method,
                "source": source,
                **extra,
            }
        )
    except ValidationError as exc:
        raise EvaluationInputError(f"the benchmark entry {row.entry_id} is not valid") from exc


async def project_benchmarks(db: AsyncSession, project_id: uuid.UUID) -> tuple[BenchmarkEntry, ...]:
    """Return a project's own benchmark entries."""
    rows = await BenchmarkRepository(db).list_for_project(project_id)
    return tuple(core_entry(row) for row in rows)


async def definition_version(
    db: AsyncSession, project: Project, version_id: uuid.UUID | None
) -> DefinitionSetVersion | None:
    """Return the definition set version a scenario of ``project`` uses; see the module doc.

    Raises:
        EvaluationInputError: ``version_id`` names a version of another project's set.
    """
    repo = DefinitionRepository(db)
    if version_id is not None:
        version = await db.get(DefinitionSetVersion, version_id)
        dset = await repo.get_set(version.set_id) if version is not None else None
        if version is None or dset is None or dset.project_id != project.id:
            raise EvaluationInputError("the scenario's definition set version is not available")
        return version
    default = ProjectSettings.of(project.settings).default_definition_set_id
    if default is not None:
        dset = await repo.get_set(default)
        if dset is not None and dset.project_id == project.id:
            return await repo.latest_version(dset.id)
    sets = await repo.list_sets(project.id)
    if len(sets) == 1:
        return await repo.latest_version(sets[0].id)
    return None


async def system_settings(db: AsyncSession, project_id: uuid.UUID) -> str:
    """Return the project's decisions about its deployments as canonical JSON, if it made any."""
    row = await db.get(DeploymentSettings, project_id)
    if row is None or not any(row.document.values()):
        return ""
    return json.dumps(row.document, sort_keys=True, separators=(",", ":"))


async def evaluation_inputs(db: AsyncSession, scan: Scan, spec: ScenarioSpec) -> EvaluationInputs:
    """Return the definitions and benchmark entries an evaluation of ``spec`` uses."""
    project = await db.get(Project, scan.project_id)
    if project is None:  # pragma: no cover - the scan's project cascades on delete
        raise EvaluationInputError("the scan's project does not exist")
    version = await definition_version(db, project, spec.definition_set_version_id)
    regions = ProjectSettings.of(project.settings).default_regions
    return EvaluationInputs(
        system=await system_settings(db, project.id),
        default_regions=tuple(sorted(regions.items())),
        definitions_source=version.source_yaml if version is not None else None,
        definition_set_version_id=version.id if version is not None else None,
        benchmarks=await project_benchmarks(db, project.id),
    )
