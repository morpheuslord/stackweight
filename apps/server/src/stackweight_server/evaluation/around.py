"""What a scan is worked out with besides its code: load, prices, settings and measurements.

All of it can change between the moment a scan arrives and the moment a worker gets to it, and
several scans can arrive before the first is worked out. So a scan keeps what was in force when
it was made, and its first evaluation, the one the history shows, uses that. An evaluation
keeps what it used too, so that a later comparison looks at it the way it was.
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight.benchmarks.model import BenchmarkEntry
from stackweight_server.db.models import (
    DefinitionSetVersion,
    Organisation,
    PriceSnapshot,
    Project,
)
from stackweight_server.db.models.enums import SnapshotStatus
from stackweight_server.evaluation.evaluator import EvaluationInputs
from stackweight_server.evaluation.inputs import project_benchmarks, system_settings
from stackweight_server.org_settings import OrgSettings
from stackweight_server.pricing.pg_source import NO_SNAPSHOT
from stackweight_server.project_settings import ProjectSettings


class Around(BaseModel):
    """Everything besides the code that decides what a scan costs and holds.

    Attributes:
        load_version: The load version; ``None`` for a cost-only evaluation.
        project: The project's settings.
        org: The organisation's settings.
        system: The project's decisions about its deployments, as canonical JSON.
        benchmarks: The project's own measurements.
        snapshots: The price list per provider. An evaluation keeps ``none`` for a provider that
            had none.
    """

    model_config = ConfigDict(extra="ignore")

    load_version: uuid.UUID | None = None
    project: ProjectSettings = Field(default_factory=ProjectSettings)
    org: OrgSettings = Field(default_factory=OrgSettings)
    system: str = ""
    benchmarks: list[BenchmarkEntry] = Field(default_factory=list)
    snapshots: dict[str, str] = Field(default_factory=dict)

    def document(self) -> dict[str, Any]:
        """Return it as JSON for a row."""
        return self.model_dump(mode="json")


async def around_now(db: AsyncSession, project: Project, load_version: uuid.UUID | None) -> Around:
    """Return what is in force in a project at this moment, with the load version given."""
    org = await db.get(Organisation, project.org_id)
    active = await db.execute(
        select(PriceSnapshot.provider, PriceSnapshot.id).where(
            PriceSnapshot.status == SnapshotStatus.ACTIVE
        )
    )
    return Around(
        load_version=load_version,
        project=ProjectSettings.of(project.settings),
        org=OrgSettings.of(org.settings if org is not None else None),
        system=await system_settings(db, project.id),
        benchmarks=list(await project_benchmarks(db, project.id)),
        snapshots={provider: str(found) for provider, found in active.all()},
    )


async def inputs_of(db: AsyncSession, around: Around) -> EvaluationInputs:
    """Return the engine's inputs from what a scan was made with.

    A load version that has been deleted since is left out, and so is a price list: the
    provider's active one answers for it.
    """
    version = (
        await db.get(DefinitionSetVersion, around.load_version)
        if around.load_version is not None
        else None
    )
    wanted = [uuid.UUID(s) for s in around.snapshots.values() if s != NO_SNAPSHOT]
    kept = await db.execute(
        select(PriceSnapshot.provider, PriceSnapshot.id).where(
            PriceSnapshot.id.in_(wanted),
            PriceSnapshot.status.in_((SnapshotStatus.ACTIVE, SnapshotStatus.SUPERSEDED)),
        )
    )
    return EvaluationInputs(
        system=around.system,
        default_regions=tuple(sorted(around.project.default_regions.items())),
        definitions_source=version.source_yaml if version is not None else None,
        definition_set_version_id=version.id if version is not None else None,
        benchmarks=tuple(around.benchmarks),
        snapshots=tuple(sorted((provider, str(found)) for provider, found in kept.all())),
    )
