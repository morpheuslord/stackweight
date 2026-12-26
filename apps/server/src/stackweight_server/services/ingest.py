"""Steps shared by uploads and agent submissions once a ``ParsedStack`` exists."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight.catalog import Catalog
from stackweight.hiding.stack import without_secrets
from stackweight.history.plain import FRAMEWORK_NAMES
from stackweight.history.words import join
from stackweight.models.parsed_stack import Deployment, Framework, ParsedStack, StackWarning
from stackweight_server.alerts.watch import look_quietly
from stackweight_server.db.models import Branch, DefinitionSetVersion, Project, Scan, ScenarioRecord
from stackweight_server.db.models.enums import BranchState, ScanStatus
from stackweight_server.evaluation.around import Around, around_now
from stackweight_server.evaluation.evaluator import UNKNOWN_TYPE, known_types
from stackweight_server.evaluation.inputs import definition_version
from stackweight_server.history import engine
from stackweight_server.history.views import SystemSettingsBody
from stackweight_server.jobs.events import ScanEvent
from stackweight_server.repositories.history import HistoryRepository
from stackweight_server.repositories.load import DefinitionRepository
from stackweight_server.repositories.scans import ScanRepository, ScenarioRepository

if TYPE_CHECKING:
    from stackweight_server.jobs.runtime import JobRuntime

BASELINE_NAME = "Baseline"
MAX_UNKNOWN_TYPE_WARNINGS = 200

type FrameworkRule = Literal["never", "tried", "free"]
"""Whether a scan may change what a deployment on the first branch is written in: ``never``,
only to one the project had it in before (``tried``: a merge or a step back that was made on
somebody's machine arrives as a plain scan), or ``free``."""


@dataclass(frozen=True, slots=True)
class FrameworkChange:
    """A deployment that is written in another framework than in the scan before."""

    name: str
    before: Framework
    after: Framework


class FrameworkChanged(Exception):
    """A scan would change a deployment's framework on the first branch."""

    def __init__(self, changes: Sequence[FrameworkChange], branch: str) -> None:
        """Say which deployments changed, and what to do."""
        self.changes = tuple(changes)
        told = join(
            f"{c.name} was {FRAMEWORK_NAMES[c.before]} and is {FRAMEWORK_NAMES[c.after]} now"
            for c in changes
        )
        super().__init__(
            f"{told}. Nothing was saved on {branch}. Start a branch and send it there, so that "
            "both can be compared first."
        )


def flag_unknown_types(stack: ParsedStack, catalog: Catalog) -> ParsedStack:
    """Add an ``unknown_type`` warning for each resource type the catalog does not know.

    Used for agent payloads: such resources are kept so they appear on the diagram, and the
    evaluator reports them as unpriced instead of trusting them for pricing.
    """
    managed = {r.type for r in stack.resources if r.mode == "managed"}
    unknown = sorted(managed - known_types(catalog))
    if not unknown:
        return stack
    shown = unknown[:MAX_UNKNOWN_TYPE_WARNINGS]
    extra = [
        StackWarning(
            code=UNKNOWN_TYPE,
            message=f"resource type {t[:200]} is not in the catalog; it is shown but not priced",
        )
        for t in shown
    ]
    if len(unknown) > len(shown):
        extra.append(
            StackWarning(
                code=UNKNOWN_TYPE,
                message=f"{len(unknown) - len(shown)} more resource types are not in the catalog",
            )
        )
    return stack.model_copy(update={"warnings": [*stack.warnings, *extra]})


def stack_stats(stack: ParsedStack, size_bytes: int) -> dict[str, int]:
    """Return the counts shown on a scan."""
    return {
        "resources": len(stack.resources),
        "edges": len(stack.edges),
        "unknowns": len(stack.unknowns),
        "warnings": len(stack.warnings),
        "files_total": stack.inventory.files_total,
        "files_parsed": stack.inventory.files_parsed,
        "files_skipped": stack.inventory.files_skipped,
        "size_bytes": size_bytes,
    }


async def _check_frameworks(
    db: AsyncSession, before: Scan, now: Sequence[Deployment], rule: FrameworkRule, branch: str
) -> None:
    """Refuse a deployment that changed its framework, unless ``rule`` lets it.

    Raises:
        FrameworkChanged: One did.
    """
    found = (before.system or {}).get("deployments") or []
    then = {d.get("name"): d.get("framework") for d in found if isinstance(d, dict)}
    changes = []
    for d in now:
        was = then.get(d.name)
        if was is None or was == d.framework:
            continue
        if rule == "tried":
            same = {"deployments": [{"name": d.name, "framework": d.framework}]}
            tried = select(Scan.id).where(
                Scan.project_id == before.project_id, Scan.system.contains(same)
            )
            if await db.scalar(tried.limit(1)) is not None:
                continue
        changes.append(FrameworkChange(d.name, was, d.framework))
    if changes:
        raise FrameworkChanged(changes, branch)


async def load_in_use(
    db: AsyncSession, project: Project, branch: Branch | None
) -> DefinitionSetVersion | None:
    """Return the load version a branch uses: its own newest one, or else the project's."""
    if branch is not None and not branch.protected:
        own = await DefinitionRepository(db).latest_on_branch(project.id, branch.id)
        if own is not None:
            return own
    return await definition_version(db, project, None)


async def keep_made_with(db: AsyncSession, scan: Scan) -> None:
    """Keep the load, prices and settings of this moment with a scan that is still to be read."""
    project = await db.get(Project, scan.project_id)
    if project is None:
        msg = f"project {scan.project_id} does not exist"
        raise LookupError(msg)
    branch = await db.get(Branch, scan.branch_id) if scan.branch_id is not None else None
    version = await load_in_use(db, project, branch)
    around = await around_now(db, project, version.id if version is not None else None)
    scan.made_with = around.document()


async def accept_stack(
    db: AsyncSession,
    scan: Scan,
    stack: ParsedStack,
    *,
    parents: Sequence[uuid.UUID] | None = None,
    load_version: DefinitionSetVersion | None = None,
    at: datetime | None = None,
    frameworks: FrameworkRule = "free",
) -> ScenarioRecord:
    """Store a scan's stack, put it on its branch and create its baseline scenario.

    The branch is locked until the caller commits, so two scans that arrive together follow
    one another instead of both following the same one.

    Args:
        db: Database session; the caller commits.
        scan: The scan the stack belongs to.
        stack: The validated stack. Secrets in it are hidden before it is stored.
        parents: What it follows; the newest scan of its branch when not given.
        load_version: The load version it was pushed with. When not given, the newest of its
            branch, or else the project's, at the time the scan was made.
        at: The time that goes into its content id; when the scan was made when not given.
        frameworks: Whether it may change a deployment's framework on the first branch.

    Returns:
        The baseline scenario.

    Raises:
        FrameworkChanged: ``frameworks`` does not let it.
    """
    # An older agent does not hide secrets, and a restored scan may be from before that.
    stack = await asyncio.to_thread(without_secrets, stack)
    project = await db.get(Project, scan.project_id)
    if project is None:
        msg = f"project {scan.project_id} does not exist"
        raise LookupError(msg)
    history = HistoryRepository(db)
    branch = await history.lock(scan.branch_id) if scan.branch_id is not None else None
    if branch is None:  # deleted while the scan was read
        branch = await history.lock((await history.main(project.id)).id)
    if parents is None:
        parents = [branch.head_scan_id] if branch and branch.head_scan_id is not None else []
    if branch is not None:
        scan.branch_id = branch.id
    settings = await history.deployment_settings(project.id)
    if settings is not None:
        body = SystemSettingsBody.model_validate(settings.document)
        stack = await asyncio.to_thread(engine.arrange, stack, body)
    known = await db.scalar(select(Scan.made_with).where(Scan.id == scan.id))
    if known is None:
        definitions = load_version or await load_in_use(db, project, branch)
        around = await around_now(db, project, definitions.id if definitions else None)
        scan.made_with = around.document()
    else:  # an upload has it since the file arrived; several can wait to be read
        kept = Around.model_validate(known).load_version
        definitions = await db.get(DefinitionSetVersion, kept) if kept is not None else None
    before = await history.scans(parents)
    first = before.get(parents[0]) if parents else None
    if frameworks != "free" and branch is not None and branch.protected and first is not None:
        await _check_frameworks(db, first, engine.deployments(stack), frameworks, branch.name)
    scan.content_id = await asyncio.to_thread(
        engine.content_id,
        stack,
        definitions.source_yaml if definitions is not None else None,
        [before[p].content_id or "" for p in parents if p in before],
        scan.message or "",
        str(scan.created_by_user_id or scan.created_by_agent_key_id or ""),
        at or scan.created_at,
    )
    scan.system = {
        "deployments": [d.model_dump(mode="json") for d in engine.deployments(stack)],
        "providers": sorted({r.provider for r in stack.resources}),
    }
    if stack.environments:
        scan.system["environments"] = [e.model_dump(mode="json") for e in stack.environments]
    picked = {d.environment for d in stack.deployments if d.environment is not None}
    if scan.environment is None and len(picked) == 1:  # picked where the agent read it
        scan.environment = picked.pop()[:100]
    await history.set_parents(scan.id, parents)
    if branch is not None:
        branch.head_scan_id = scan.id
        if branch.state is not BranchState.OPEN:
            branch.state = BranchState.OPEN
    size = len(stack.to_canonical_json())
    await ScanRepository(db).store_parsed_stack(
        scan.id, stack.model_dump(mode="json"), size_bytes=size
    )
    scan.tool_version = stack.tool_version[:64]
    scan.schema_version = stack.schema_version
    scan.stack_kind = stack.stack_kind
    scan.stats = stack_stats(stack, size)
    scan.status = ScanStatus.EVALUATING
    scan.error = None
    baseline = await ScenarioRepository(db).add(scan.id, BASELINE_NAME, is_baseline=True)
    if definitions is not None and not definitions.shared:
        baseline.definition_set_version_id = definitions.id
    await db.flush()
    return baseline


async def fail_scan(rt: JobRuntime, scan_id: uuid.UUID, message: str) -> None:
    """Mark a scan failed with a plain message and tell its subscribers."""
    async with rt.sessionmaker() as db:
        await ScanRepository(db).set_status(scan_id, ScanStatus.FAILED, error=message)
        scan = await db.get(Scan, scan_id)
        if scan is not None and scan.branch_id is not None:
            await HistoryRepository(db).drop_unused_branch(scan.branch_id)
        await db.commit()
    if scan is not None:
        await look_quietly(rt.sessionmaker, scan.project_id)
    await rt.events.publish(scan_id, ScanEvent(stage="failed", message=message))
