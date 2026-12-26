"""Where a new scan goes: which branch, after which scan and with which load version."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from sqlalchemy.exc import IntegrityError

from stackweight.load.definitions import DefinitionError, compile_definitions
from stackweight_server.db.models import (
    Branch,
    DefinitionSetVersion,
    Project,
    Scan,
    ScenarioRecord,
)
from stackweight_server.db.models.enums import BranchState
from stackweight_server.history.refs import check_name, resolve
from stackweight_server.jobs.events import ScanEvent
from stackweight_server.problems import (
    ConflictProblem,
    NotFoundProblem,
    PayloadTooLargeProblem,
    TooManyRequestsProblem,
    UnprocessableProblem,
)
from stackweight_server.project_settings import ProjectSettings
from stackweight_server.repositories.history import HistoryRepository
from stackweight_server.repositories.load import DefinitionRepository
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.ingest import load_in_use

_HOUR: Final = 3600
DEFAULT_SET_NAME = "Load"
"""The definition set made for a project's first pushed load definition."""


_FIELD_LIMITS: Final = {
    "branch": 100,
    "message": 500,
    "parent": 200,
    "new_history": 5,
    "environment": 100,
}


@dataclass(frozen=True, slots=True)
class PushTarget:
    """Where the caller wants a scan to go. The defaults put it next on ``main``.

    ``environment`` is the one to read its code for.
    """

    branch: str | None = None
    message: str | None = None
    parent: str | None = None
    new_history: bool = False
    environment: str | None = None


def with_fields(target: PushTarget, fields: Mapping[str, str]) -> PushTarget:
    """Return a target with what the fields of an upload form say where it says nothing.

    Raises:
        UnprocessableProblem: A field is too long.
    """
    for name, limit in _FIELD_LIMITS.items():
        if len(fields.get(name, "")) > limit:
            raise UnprocessableProblem(
                f"The field {name} is longer than {limit} characters.",
                extra={"code": "field_too_long"},
            )
    return PushTarget(
        branch=target.branch or fields.get("branch") or None,
        message=target.message or fields.get("message") or None,
        parent=target.parent or fields.get("parent") or None,
        new_history=target.new_history
        or fields.get("new_history", "").lower() in ("true", "1", "on"),
        environment=(target.environment or fields.get("environment") or "").strip() or None,
    )


def bad_name(exc: ValueError) -> UnprocessableProblem:
    """Return the problem for a branch or tag name that is not allowed."""
    return UnprocessableProblem(f"This name cannot be used: {exc}.", extra={"code": "bad_name"})


def not_latest(branch: Branch, head: str | None, number: int | None) -> ConflictProblem:
    """Return the problem for a push that does not follow the newest scan."""
    return ConflictProblem(
        f"{branch.name} has a newer scan"
        + (f", #{number}" if number is not None else "")
        + ". Get it first, then push again.",
        extra={"code": "not_latest", "head": head, "head_number": number},
    )


async def place(ctx: ServiceContext, project_id: uuid.UUID, target: PushTarget) -> Branch:
    """Return the branch a scan goes on, locked, after checking that it may follow its head.

    With ``new_history`` the branch is made, with nothing on it.

    Raises:
        NotFoundProblem: There is no such branch.
        ConflictProblem: The branch is closed, its name is taken, or ``parent`` is not its
            newest scan (code ``not_latest``).
        UnprocessableProblem: The new branch's name is not allowed.
    """
    repo = HistoryRepository(ctx.db)
    if target.new_history:
        return await _new_line(ctx, repo, project_id, target)
    found = (
        await repo.branch(project_id, target.branch)
        if target.branch
        else await repo.main(project_id)
    )
    branch = await repo.lock(found.id) if found is not None else None
    if branch is None:
        raise NotFoundProblem(
            f"There is no branch {target.branch}. Start it first.",
            extra={"code": "branch_not_found"},
        )
    if branch.state is BranchState.CLOSED:
        raise ConflictProblem(
            f"The branch {branch.name} is closed. Open it first.", extra={"code": "branch_closed"}
        )
    if target.parent is not None:
        head = (await repo.scans([branch.head_scan_id])) if branch.head_scan_id else {}
        newest = next(iter(head.values()), None)
        try:
            seen = await resolve(ctx.db, project_id, target.parent)
        except NotFoundProblem:
            seen = None
        if seen is None or newest is None or seen.id != newest.id:
            raise not_latest(
                branch,
                newest.short_id if newest is not None else None,
                newest.number if newest is not None else None,
            )
    return branch


async def _new_line(
    ctx: ServiceContext, repo: HistoryRepository, project_id: uuid.UUID, target: PushTarget
) -> Branch:
    if target.parent is not None:
        raise UnprocessableProblem(
            "A new history has no parent.", extra={"code": "parent_not_allowed"}
        )
    if not target.branch:
        raise UnprocessableProblem(
            "A new history needs a branch name.", extra={"code": "branch_required"}
        )
    try:
        check_name(target.branch)
    except ValueError as exc:
        raise bad_name(exc) from exc
    try:
        async with ctx.db.begin_nested():
            return await repo.add_branch(
                project_id, target.branch, created_by=ctx.principal.person_id
            )
    except IntegrityError as exc:
        raise branch_taken(target.branch) from exc


def branch_taken(name: str) -> ConflictProblem:
    """Return the problem for a branch name that is in use."""
    return ConflictProblem(
        f"There is a branch {name} already.", extra={"code": "branch_exists", "name": name}
    )


async def limit_submissions(ctx: ServiceContext) -> None:
    """Count one new scan against an agent key's hour; a person's own are not counted.

    Raises:
        TooManyRequestsProblem: The key made more than ``AGENT_SUBMISSIONS_PER_HOUR``.
    """
    if ctx.principal.agent_key_id is None:
        return
    limiter = ctx.services.rate_limiter
    key = f"agent-submit:{ctx.principal.agent_key_id}"
    if not await limiter.hit(key, ctx.services.settings.agent_submissions_per_hour, _HOUR):
        raise TooManyRequestsProblem(
            "This agent key has sent too many scans. Try again later.",
            headers={"Retry-After": str(await limiter.retry_after(key))},
        )


async def load_on(
    ctx: ServiceContext, project: Project, branch: Branch
) -> DefinitionSetVersion | None:
    """Return the load version a branch uses: its own newest one, or else the project's."""
    return await load_in_use(ctx.db, project, branch)


async def start_evaluation(ctx: ServiceContext, scan: Scan, baseline: ScenarioRecord) -> None:
    """Queue the first evaluation of an accepted scan, once it is committed."""
    await ctx.services.events.publish(
        scan.id, ScanEvent(stage="evaluating", message="Estimating the baseline")
    )
    await asyncio.to_thread(ctx.services.jobs.evaluate_scenario, baseline.id, with_sweep=True)


async def pushed_load(
    ctx: ServiceContext, project: Project, branch: Branch, load_yaml: str, message: str | None
) -> DefinitionSetVersion:
    """Return the load version a definition is on a branch: the one in use, or a new one.

    A definition that is what the branch uses already makes no version. A new one pushed on the
    first branch counts for the whole project; one pushed on another branch counts there until
    that branch is merged.

    Raises:
        PayloadTooLargeProblem: It is larger than ``MAX_DEFINITIONS_BYTES``.
        UnprocessableProblem: It does not compile (``diagnostics`` lists why).
    """
    limit = ctx.services.settings.max_definitions_bytes
    if len(load_yaml.encode("utf-8")) > limit:
        raise PayloadTooLargeProblem(
            f"The load definition is larger than the limit of {limit} bytes.",
            extra={"code": "payload_too_large", "limit_bytes": limit},
        )
    repo = DefinitionRepository(ctx.db)
    now = await load_on(ctx, project, branch)
    if now is not None and now.source_yaml == load_yaml:
        return now
    try:
        compiled = await asyncio.to_thread(compile_definitions, load_yaml)
    except DefinitionError as exc:
        raise UnprocessableProblem(
            "The load definition has errors.",
            extra={
                "code": "invalid_definitions",
                "diagnostics": [d.model_dump(mode="json") for d in exc.diagnostics],
            },
        ) from exc
    if now is not None:
        set_id = now.set_id
    else:
        sets = await repo.list_sets(project.id)
        same = next((s for s in sets if s.name == DEFAULT_SET_NAME), None)
        dset = same or await repo.add_set(project.id, DEFAULT_SET_NAME)
        set_id = dset.id
        if len(sets) > (1 if same is not None else 0):
            # Several sets and no default: the pushed one is the one that counts from now on.
            settings = ProjectSettings.of(project.settings)
            project.settings = settings.model_copy(
                update={"default_definition_set_id": set_id}
            ).model_dump(mode="json")
    return await repo.add_version(
        set_id,
        load_yaml,
        {
            "doc": compiled.doc.model_dump(mode="json"),
            "warnings": [d.model_dump(mode="json") for d in compiled.warnings],
        },
        created_by=ctx.principal.person_id,
        created_by_agent_key_id=ctx.principal.agent_key_id,
        message=message,
        branch_id=None if branch.protected else branch.id,
    )
