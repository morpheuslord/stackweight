"""Projects and their access grants."""

from __future__ import annotations

import functools
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Final

from fastapi import APIRouter, Body, Response
from pydantic import BaseModel

from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.schemas import Name, Slug, StrictModel
from stackweight_server.db.models import Project, ProjectGrant
from stackweight_server.jobs.runtime import builtin_catalog
from stackweight_server.project_settings import ProjectSettings
from stackweight_server.rbac.authorizer import ProjectAccess
from stackweight_server.rbac.permissions import Permission, ProjectRole, SubjectType
from stackweight_server.repositories.projects import GrantSpec
from stackweight_server.repositories.summaries import BaselineSummary
from stackweight_server.services.projects import ProjectService

router = APIRouter(tags=["projects"])


class ProjectCreateIn(StrictModel):
    """A new project."""

    name: Name
    slug: Slug


class ProjectUpdateIn(StrictModel):
    """Changes to a project. Settings not listed keep their value."""

    name: Name | None = None
    settings: dict[str, Any] | None = None


HIDDEN_ITEMS_SHOWN: Final = 6
"""Most hidden-cost rules listed in a baseline summary."""


class TopBottleneckOut(BaseModel):
    """The resource and dimension with the highest peak utilisation."""

    address: str
    dimension: str | None
    util_peak: float | None
    """Peak utilisation as a fraction of capacity (1.0 is full); ``None`` when unbounded."""
    saturation_scale: float | None = None
    """The driver scale at which it reaches full utilisation, when one was found."""


class HiddenCostOut(BaseModel):
    """One hidden-cost rule that fired in an estimate, summed over its line items."""

    rule_id: str
    title: str
    monthly_usd: Decimal | None
    """The sum of its priced line items; ``None`` when none of them is priced (unknown)."""
    partial: bool
    """Some of its line items are priced and some are not, so ``monthly_usd`` is a floor."""
    resources: int
    """How many resources its line items are on."""


@functools.cache
def _rule_titles() -> Mapping[str, str]:
    return {r.id: r.title for r in builtin_catalog().hidden_rules() if r.title}


def _title(rule_id: str) -> str:
    found = _rule_titles().get(rule_id)
    if found:
        return found
    words = rule_id.split(".", 1)[-1].replace("_", " ").strip()
    return words[:1].upper() + words[1:] if words else rule_id


def _decimal(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def hidden_costs(items: Sequence[Mapping[str, Any]]) -> list[HiddenCostOut]:
    """Sum hidden-cost line items per rule: largest first, unknown amounts last.

    An item counts as priced when it says so and has a monthly figure; a rule with no priced
    item has no amount rather than zero.
    """
    by_rule: dict[str, tuple[Decimal | None, int, int, set[str]]] = {}
    for item in items:
        rule = item.get("rule_id") or item.get("component_id")
        if not isinstance(rule, str) or not rule:
            continue
        total, priced, unpriced, addresses = by_rule.get(rule, (None, 0, 0, set()))
        monthly = _decimal(item.get("monthly_usd")) if item.get("priced") else None
        if monthly is None:
            unpriced += 1
        else:
            total = (total or Decimal(0)) + monthly
            priced += 1
        address = item.get("address")
        if isinstance(address, str):
            addresses.add(address)
        by_rule[rule] = (total, priced, unpriced, addresses)
    out = [
        HiddenCostOut(
            rule_id=rule,
            title=_title(rule),
            monthly_usd=total,
            partial=priced > 0 and unpriced > 0,
            resources=len(addresses),
        )
        for rule, (total, priced, unpriced, addresses) in by_rule.items()
    ]
    out.sort(
        key=lambda h: (h.monthly_usd is None, -(h.monthly_usd or Decimal(0)), h.title, h.rule_id)
    )
    return out


class BaselineSummaryOut(BaseModel):
    """The latest stored evaluation of a project's baseline scenario.

    Money is in US dollars as decimal text, as in the full estimate.
    """

    scan_id: uuid.UUID
    evaluated_at: datetime
    monthly_usd: Decimal | None
    range_low_usd: Decimal | None
    range_high_usd: Decimal | None
    hidden_usd: Decimal | None
    coverage_score: float | None
    unpriced: int
    assumed: int
    top_bottleneck: TopBottleneckOut | None
    hidden_items: list[HiddenCostOut] = []
    """The largest hidden costs found (at most six), unknown amounts last."""
    hidden_count: int = 0
    """How many hidden-cost rules fired in all, listed or not."""

    @classmethod
    def of(cls, row: BaselineSummary | None) -> BaselineSummaryOut | None:
        """Build from the figures the database extracted, or ``None`` without one."""
        if row is None:
            return None

        def money(text: str | None) -> Decimal | None:
            return Decimal(text) if text is not None else None

        top = None
        if row.top_address is not None:
            top = TopBottleneckOut(
                address=row.top_address,
                dimension=row.top_dimension,
                util_peak=float(row.top_util_peak) if row.top_util_peak is not None else None,
                saturation_scale=(
                    float(row.top_saturation_scale)
                    if row.top_saturation_scale is not None
                    else None
                ),
            )
        hidden = hidden_costs(row.hidden_items)
        return cls(
            scan_id=row.scan_id,
            evaluated_at=row.evaluated_at,
            monthly_usd=money(row.monthly_usd),
            range_low_usd=money(row.range_low_usd),
            range_high_usd=money(row.range_high_usd),
            hidden_usd=money(row.hidden_usd),
            coverage_score=float(row.coverage_score) if row.coverage_score is not None else None,
            unpriced=int(row.unpriced or 0),
            assumed=int(row.assumed or 0),
            top_bottleneck=top,
            hidden_items=hidden[:HIDDEN_ITEMS_SHOWN],
            hidden_count=len(hidden),
        )


class ProjectOut(BaseModel):
    """A project, its settings and what the caller may do with it.

    The organisation project list returns the same shape for every project, so a screen
    needs no extra request per project.
    """

    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    slug: str
    created_at: datetime
    baseline: BaselineSummaryOut | None = None
    settings: ProjectSettings
    my_role: ProjectRole | None
    """The highest project role that reaches the caller; organisation owners and admins
    count as maintainers. ``None`` when no role reaches the caller."""
    my_permissions: list[Permission]
    created_by: uuid.UUID | None
    """Who created the project; ``None`` for projects made before creators were recorded."""
    mine: bool
    """Whether the caller created the project or holds a grant on it in their own name (not
    through a team or an organisation role). The project list's "Mine" filter uses it."""

    @classmethod
    def of(
        cls,
        project: Project,
        access: ProjectAccess,
        baseline: BaselineSummary | None = None,
        *,
        mine: bool = False,
    ) -> ProjectOut:
        """Build from a row, the caller's access, the latest baseline figures and ``mine``."""
        return cls(
            id=project.id,
            org_id=project.org_id,
            name=project.name,
            slug=project.slug,
            created_at=project.created_at,
            baseline=BaselineSummaryOut.of(baseline),
            settings=ProjectSettings.of(project.settings),
            my_role=access.role,
            my_permissions=sorted(access.permissions),
            created_by=project.created_by,
            mine=mine,
        )


class GrantIn(StrictModel):
    """One grant in the full list sent to ``PUT /grants``."""

    subject_type: SubjectType
    subject_id: uuid.UUID
    role: ProjectRole


class GrantOut(BaseModel):
    """A project role held by a user or a team."""

    id: uuid.UUID
    subject_type: SubjectType
    subject_id: uuid.UUID
    role: ProjectRole

    @classmethod
    def of(cls, grant: ProjectGrant) -> GrantOut:
        """Build from a row."""
        return cls(
            id=grant.id,
            subject_type=grant.subject_type,
            subject_id=grant.subject_id,
            role=grant.role,
        )


@router.get("/orgs/{org_id}/projects", summary="List projects")
async def list_projects(org_id: uuid.UUID, ctx: Context) -> list[ProjectOut]:
    """Return the projects in the organisation that the caller can read.

    Each carries the caller's role and permissions on it and the figures of its latest
    baseline evaluation (monthly total, coverage, top bottleneck). The whole list takes a
    fixed number of queries, however many projects it holds.
    """
    rows = await ProjectService(ctx).list_with_baselines(org_id)
    return [ProjectOut.of(p, a, b, mine=m) for p, a, b, m in rows]


@router.post("/orgs/{org_id}/projects", status_code=201, summary="Create a project")
async def create_project(org_id: uuid.UUID, body: ProjectCreateIn, ctx: Context) -> ProjectOut:
    """Create a project in the organisation."""
    service = ProjectService(ctx)
    project = await service.create(org_id, body.name, body.slug)
    _, access = await service.get(project.id)
    return ProjectOut.of(project, access, mine=await service.is_mine(project))


@router.get("/projects/{project_id}", summary="Get a project")
async def get_project(project_id: uuid.UUID, ctx: Context) -> ProjectOut:
    """Return a project with the caller's ``my_role`` and ``my_permissions`` on it."""
    service = ProjectService(ctx)
    project, access = await service.get(project_id)
    baseline = await service.baseline(project.id)
    return ProjectOut.of(project, access, baseline, mine=await service.is_mine(project))


@router.patch("/projects/{project_id}", summary="Update a project")
async def update_project(project_id: uuid.UUID, body: ProjectUpdateIn, ctx: Context) -> ProjectOut:
    """Rename the project or change its settings."""
    service = ProjectService(ctx)
    project = await service.update(project_id, name=body.name, settings=body.settings)
    access = await ctx.authorizer.project_access(ctx.principal, project_id)
    baseline = await service.baseline(project.id)
    return ProjectOut.of(project, access, baseline, mine=await service.is_mine(project))


@router.delete("/projects/{project_id}", status_code=204, summary="Delete a project")
async def delete_project(project_id: uuid.UUID, ctx: Context) -> Response:
    """Delete the project and everything in it.

    Its scans, scenarios, definitions, benchmarks, access grants, agent keys and the uploaded
    archives kept on disk go with it. Needs ``project.delete`` (project maintainers and
    organisation owners and admins). Recorded in the audit log.
    """
    await ProjectService(ctx).delete(project_id)
    return Response(status_code=204)


@router.get("/projects/{project_id}/grants", summary="List access grants")
async def list_grants(project_id: uuid.UUID, ctx: Context) -> list[GrantOut]:
    """Return who holds which role on the project."""
    return [GrantOut.of(g) for g in await ProjectService(ctx).list_grants(project_id)]


@router.put("/projects/{project_id}/grants", summary="Replace access grants")
async def replace_grants(
    project_id: uuid.UUID,
    body: Annotated[list[GrantIn], Body(max_length=500)],
    ctx: Context,
) -> list[GrantOut]:
    """Replace the full list of grants. Sending the same list again changes nothing."""
    specs = [GrantSpec(g.subject_type, g.subject_id, g.role) for g in body]
    return [GrantOut.of(g) for g in await ProjectService(ctx).replace_grants(project_id, specs)]


@router.delete(
    "/projects/{project_id}/grants/{grant_id}", status_code=204, summary="Remove a grant"
)
async def delete_grant(project_id: uuid.UUID, grant_id: uuid.UUID, ctx: Context) -> Response:
    """Remove one grant."""
    await ProjectService(ctx).delete_grant(project_id, grant_id)
    return Response(status_code=204)
