"""Changing the history: branches, merges, tags and bringing a version back."""

from __future__ import annotations

import asyncio
import shutil
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Literal

from sqlalchemy.exc import IntegrityError

from stackweight.history.model import Change
from stackweight.models.parsed_stack import ParsedStack
from stackweight_server.db.models import (
    Branch,
    DefinitionSetVersion,
    Project,
    Scan,
    ScanTag,
    ScenarioRecord,
)
from stackweight_server.db.models.enums import BranchState, ScanSource
from stackweight_server.db.models.history import LIVE_TAG
from stackweight_server.evaluation.inputs import definition_version
from stackweight_server.evaluation.store import EvaluationInputError, Evaluations
from stackweight_server.history import engine
from stackweight_server.history.comparing import Comparisons
from stackweight_server.history.extras import ScanExtras, scan_extras
from stackweight_server.history.graph import ancestors, merge_base
from stackweight_server.history.refs import check_name, resolve
from stackweight_server.history.views import MergeConflictOut, SystemSettingsBody
from stackweight_server.ingest.bodies import remove_quietly
from stackweight_server.jobs.runtime import upload_path
from stackweight_server.problems import ConflictProblem, NotFoundProblem, UnprocessableProblem
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.load import DefinitionRepository
from stackweight_server.repositories.scans import EvaluationRepository, ScanRepository
from stackweight_server.services.changes import limit_comparisons
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.history import (
    BRANCH_NOT_FOUND,
    BranchView,
    HistoryService,
    TagView,
)
from stackweight_server.services.ingest import accept_stack
from stackweight_server.services.pushes import (
    PushTarget,
    bad_name,
    branch_taken,
    limit_submissions,
    load_on,
    place,
    pushed_load,
    start_evaluation,
)

type Side = Literal["ours", "theirs"]

MOST_BRANCHES: Final = 500
MOST_TAGS: Final = 500


@dataclass(frozen=True, slots=True)
class MergeDone:
    """What a merge did, or would do."""

    conflicts: list[MergeConflictOut]
    change: Change | None = None
    scan: Scan | None = None
    extras: ScanExtras | None = None


@dataclass(frozen=True, slots=True)
class _Line:
    """One side of a merge: a branch, its newest scan and what that is made of."""

    branch: Branch
    head: Scan
    stack: ParsedStack
    load_yaml: str | None


def _checked(name: str) -> str:
    try:
        return check_name(name)
    except ValueError as exc:
        raise bad_name(exc) from exc


def _read(scan: Scan) -> Scan:
    if scan.content_id is None:
        raise ConflictProblem(
            f"Scan #{scan.number} has not been read, so there is nothing to keep yet.",
            extra={"code": "not_read"},
        )
    return scan


class BranchService:
    """History endpoints that write. Every method checks permissions first.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and what the methods share."""
        self.ctx = ctx
        self.history = HistoryService(ctx)
        self.repo = self.history.repo

    # -- branches ------------------------------------------------------------------------------

    async def create(self, project_id: uuid.UUID, name: str, start: str) -> BranchView:
        """Start a branch from a version.

        Raises:
            ConflictProblem: The name is taken, the version was not read, or the project has
                too many branches.
        """
        project = await self.history.require(project_id, Permission.HISTORY_WRITE)
        _checked(name)
        scan = _read(await resolve(self.ctx.db, project_id, start))
        if len(await self.repo.branches(project_id)) >= MOST_BRANCHES:
            raise ConflictProblem(
                f"A project can have {MOST_BRANCHES} branches. Delete one first.",
                extra={"code": "too_many_branches"},
            )
        await self._free(project_id, name)
        try:
            async with self.ctx.db.begin_nested():
                branch = await self.repo.add_branch(
                    project_id, name, head=scan.id, created_by=self.ctx.principal.person_id
                )
        except IntegrityError as exc:
            raise branch_taken(name) from exc
        await self.ctx.audit(
            "branch.created",
            "branch",
            branch.id,
            org_id=project.org_id,
            data={"name": name, "from": scan.number},
        )
        await self.ctx.commit()
        return await self.history.view_of(branch)

    async def _free(self, project_id: uuid.UUID, name: str) -> None:
        """Refuse a branch name that is a tag: a version's name must mean one thing."""
        if await self.repo.tag(project_id, name) is not None:
            raise ConflictProblem(
                f"There is a tag {name} already.", extra={"code": "name_taken", "name": name}
            )

    async def _branch(self, branch_id: uuid.UUID) -> tuple[Branch, Project]:
        branch = await self.ctx.db.get(Branch, branch_id)
        if branch is None:
            raise NotFoundProblem(BRANCH_NOT_FOUND)
        try:
            project = await self.history.require(branch.project_id, Permission.HISTORY_WRITE)
        except NotFoundProblem as exc:
            raise NotFoundProblem(BRANCH_NOT_FOUND) from exc
        locked = await self.repo.lock(branch_id)
        if locked is None:  # deleted between the two reads
            raise NotFoundProblem(BRANCH_NOT_FOUND)
        return locked, project

    async def patch(
        self, branch_id: uuid.UUID, name: str | None, state: Literal["open", "closed"] | None
    ) -> BranchView:
        """Rename a branch, close it or open it again.

        Raises:
            ForbiddenProblem: A protected branch is renamed by somebody who is no maintainer.
            ConflictProblem: The name is taken, or a protected branch would be closed.
        """
        branch, project = await self._branch(branch_id)
        data: dict[str, str] = {"name": branch.name}
        if name is not None and name != branch.name:
            if branch.protected:
                await self.history.require(project.id, Permission.PROJECT_SETTINGS_UPDATE)
            _checked(name)
            await self._free(project.id, name)
            data["renamed_to"] = name
        if state is not None and state != branch.state.value:
            if branch.protected:
                raise ConflictProblem(
                    f"{branch.name} is protected and stays open.", extra={"code": "protected"}
                )
            data["state"] = state
        if len(data) > 1:
            try:
                async with self.ctx.db.begin_nested():
                    branch.name = data.get("renamed_to", branch.name)
                    branch.state = BranchState(data.get("state", branch.state.value))
                    await self.ctx.db.flush()
            except IntegrityError as exc:
                raise branch_taken(str(name)) from exc
            await self.ctx.audit(
                "branch.updated", "branch", branch.id, org_id=project.org_id, data=data
            )
        await self.ctx.commit()
        await self.ctx.db.refresh(branch)
        return await self.history.view_of(branch)

    async def delete(self, branch_id: uuid.UUID, *, force: bool) -> None:
        """Delete a branch's name; its scans stay in the project.

        Raises:
            ConflictProblem: It is protected, or no other branch has its scans and ``force``
                is not given.
        """
        branch, project = await self._branch(branch_id)
        if branch.protected:
            raise ConflictProblem(
                f"{branch.name} is protected and cannot be deleted.", extra={"code": "protected"}
            )
        links = await self.repo.links(project.id)
        others: set[uuid.UUID] = set()
        for other in await self.repo.branches(project.id):
            if other.id != branch.id:
                others |= ancestors(links, other.head_scan_id)
        only_here = ancestors(links, branch.head_scan_id) - others
        if only_here and not force:
            count = len(only_here)
            raise ConflictProblem(
                f"{branch.name} has {count} scan{'s' if count != 1 else ''} that no other branch "
                "has. Merge it first, or delete it anyway.",
                extra={"code": "not_merged", "scans": count},
            )
        name = branch.name
        await self.ctx.db.delete(branch)
        await self.ctx.audit(
            "branch.deleted",
            "branch",
            branch_id,
            org_id=project.org_id,
            data={"name": name, "unmerged_scans": len(only_here)},
        )
        await self.ctx.commit()

    # -- merging -------------------------------------------------------------------------------

    async def _line(self, project: Project, branch: Branch) -> _Line:
        head = await self.ctx.db.get(Scan, branch.head_scan_id) if branch.head_scan_id else None
        if head is None:
            raise ConflictProblem(
                f"The branch {branch.name} has no scan yet.", extra={"code": "empty_branch"}
            )
        load = await load_on(self.ctx, project, branch)
        return _Line(
            branch, head, await self._stack(head), load.source_yaml if load is not None else None
        )

    async def _stack(self, scan: Scan) -> ParsedStack:
        record = await ScanRepository(self.ctx.db).get_parsed_stack(scan.id)
        if record is None:
            raise ConflictProblem(f"Scan #{scan.number} was not read.", extra={"code": "not_read"})
        return await asyncio.to_thread(ParsedStack.model_validate, record.document)

    async def _load_then(self, project: Project, base: Scan, lines: list[_Line]) -> str | None:
        """Return the load definition two lines shared before one of them changed it.

        That is the one pushed with the last scan both have. When that scan used the project's,
        it is the project's as it was just before either branch got a version of its own.
        """
        pinned = await Comparisons(self.ctx.db, self._runner()).pinned_load(base)
        if pinned is not None:
            return pinned
        repo = DefinitionRepository(self.ctx.db)
        now = await definition_version(self.ctx.db, project, None)
        if now is None:
            return None
        own = [line.branch.id for line in lines if not line.branch.protected]
        first = await repo.first_after(project.id, own, base.created_at)
        found = await repo.shared_at(now.set_id, first or base.created_at)
        return found.source_yaml if found is not None else None

    def _runner(self) -> Evaluations:
        services = self.ctx.services
        return Evaluations(self.ctx.db, services.evaluator, services.eval_executor)

    async def merge(
        self,
        project_id: uuid.UUID,
        source: str,
        into: str,
        *,
        message: str,
        choices: dict[str, Side],
        dry_run: bool,
    ) -> MergeDone:
        """Merge a branch into another, deployment by deployment.

        Raises:
            ConflictProblem: There is nothing to merge, a branch is empty or closed, or both
                sides changed the same deployment and ``choices`` does not settle it.
            UnprocessableProblem: Both are the same branch.
        """
        project = await self.history.require(project_id, Permission.HISTORY_WRITE)
        if source == into:
            raise UnprocessableProblem(
                "A branch cannot be merged into itself.", extra={"code": "same_branch"}
            )
        ours = await self._line(project, await place(self.ctx, project_id, PushTarget(into)))
        theirs = await self._line(project, await self.history.branch(project_id, source))
        links = await self.repo.links(project_id)
        if theirs.head.id in ancestors(links, ours.head.id):
            raise ConflictProblem(
                f"{into} has everything {source} has.", extra={"code": "nothing_to_merge"}
            )
        base_id = merge_base(links, ours.head.id, theirs.head.id)
        base_scan = await self.ctx.db.get(Scan, base_id) if base_id is not None else None
        base = (
            (
                await self._stack(base_scan),
                await self._load_then(project, base_scan, [ours, theirs]),
            )
            if base_scan is not None
            else None
        )
        settings = await self.repo.deployment_settings(project_id)
        result = await asyncio.to_thread(
            engine.merge,
            base,
            (ours.stack, ours.load_yaml),
            (theirs.stack, theirs.load_yaml),
            choices,
            SystemSettingsBody.model_validate(settings.document) if settings else None,
            datetime.now(UTC),
        )
        conflicts = [
            MergeConflictOut(key=c.name, detail=c.reason, ours=c.ours, theirs=c.theirs)
            for c in result.conflicts
        ]
        if dry_run:
            change = None
            if result.stack is not None:
                change = await self._preview(ours, result.stack, result.load_yaml)
            await self.ctx.db.rollback()  # lets go of the branch
            return MergeDone(conflicts, change)
        if result.stack is None:
            raise ConflictProblem(
                "Both branches changed the same thing. Say which side to keep.",
                extra={
                    "code": "merge_conflict",
                    "conflicts": [c.model_dump(mode="json") for c in conflicts],
                },
            )
        scan, baseline = await self._save_merge(
            project, ours, theirs, result.stack, result.load_yaml, message
        )
        await self.ctx.commit()
        await start_evaluation(self.ctx, scan, baseline)
        if result.load_yaml != ours.load_yaml:
            await asyncio.to_thread(self.ctx.services.jobs.refresh_project, project_id)
        return MergeDone([], scan=scan, extras=(await scan_extras(self.ctx.db, [scan]))[scan.id])

    async def _preview(
        self, ours: _Line, stack: ParsedStack, load_yaml: str | None
    ) -> Change | None:
        """Work out what a merge would do to the branch, or ``None`` when nothing can say."""
        await limit_comparisons(self.ctx)
        work = Comparisons(self.ctx.db, self._runner())
        try:
            pair = await work.what_if(ours.head, stack, load_yaml)
            return await work.compute(pair, same_inputs=False, progress=None)
        except EvaluationInputError as exc:
            raise ConflictProblem(
                f"The merge cannot be worked out: {exc}.", extra={"code": "not_estimated"}
            ) from exc

    async def _save_merge(
        self,
        project: Project,
        ours: _Line,
        theirs: _Line,
        stack: ParsedStack,
        load_yaml: str | None,
        message: str,
    ) -> tuple[Scan, ScenarioRecord]:
        await limit_submissions(self.ctx)
        said = message.strip() or f"Merge {theirs.branch.name}"
        load = None
        if load_yaml is not None and load_yaml != ours.load_yaml:
            load = await pushed_load(self.ctx, project, ours.branch, load_yaml, said)
        scan = await self._new_scan(project.id, ScanSource.MERGE, ours.branch, said)
        baseline = await accept_stack(
            self.ctx.db, scan, stack, parents=[ours.head.id, theirs.head.id], load_version=load
        )
        if not theirs.branch.protected:
            theirs.branch.state = BranchState.MERGED
            theirs.branch.merged_scan_id = scan.id
        await self.ctx.audit(
            "branch.merged",
            "branch",
            theirs.branch.id,
            org_id=project.org_id,
            data={"from": theirs.branch.name, "into": ours.branch.name, "scan": scan.number},
        )
        return scan, baseline

    async def _new_scan(
        self, project_id: uuid.UUID, source: ScanSource, branch: Branch, message: str
    ) -> Scan:
        return await ScanRepository(self.ctx.db).add(
            project_id,
            source,
            created_by_user_id=self.ctx.principal.user_id,
            created_by_agent_key_id=self.ctx.principal.agent_key_id,
            branch_id=branch.id,
            message=message[:500],
        )

    # -- tags ----------------------------------------------------------------------------------

    async def _tagging(self, project_id: uuid.UUID, name: str) -> Project:
        live = name == LIVE_TAG
        needed = Permission.PROJECT_SETTINGS_UPDATE if live else Permission.HISTORY_WRITE
        return await self.history.require(project_id, needed)

    async def tag(self, project_id: uuid.UUID, name: str, ref: str) -> TagView:
        """Name a version, or move the name to another one.

        Raises:
            ConflictProblem: A branch has this name, the version was not read, or there are too
                many tags.
        """
        project = await self._tagging(project_id, name)
        _checked(name)
        scan = _read(await resolve(self.ctx.db, project_id, ref))
        if await self.repo.branch(project_id, name) is not None:
            raise branch_taken(name)
        tag = await self.repo.tag(project_id, name)
        before = tag.scan_id if tag is not None else None
        if tag is None:
            if len(await self.repo.tags(project_id)) >= MOST_TAGS:
                raise ConflictProblem(
                    f"A project can have {MOST_TAGS} tags. Remove one first.",
                    extra={"code": "too_many_tags"},
                )
            tag = ScanTag(project_id=project_id, name=name, scan_id=scan.id)
            self.ctx.db.add(tag)
        tag.scan_id = scan.id
        tag.created_by = self.ctx.principal.person_id
        await self.ctx.audit(
            "tag.set",
            "scan",
            scan.id,
            org_id=project.org_id,
            data={"name": name, "scan": scan.number, "before": str(before) if before else None},
        )
        try:
            await self.ctx.commit()
        except IntegrityError as exc:
            await self.ctx.db.rollback()
            raise ConflictProblem(
                "Somebody set this tag at the same moment. Try again.", extra={"code": "busy"}
            ) from exc
        await self.ctx.db.refresh(tag)
        if name == LIVE_TAG:
            # Its total is kept up to date from now on, so it starts from today's prices.
            await asyncio.to_thread(self.ctx.services.jobs.refresh_project, project_id)
        return TagView(tag, scan.number)

    async def untag(self, project_id: uuid.UUID, name: str) -> None:
        """Remove a tag; the scan stays.

        Raises:
            NotFoundProblem: There is no such tag.
        """
        project = await self._tagging(project_id, name)
        tag = await self.repo.tag(project_id, name)
        if tag is None:
            raise NotFoundProblem(f"There is no tag {name}.", extra={"code": "tag_not_found"})
        await self.ctx.audit(
            "tag.removed", "scan", tag.scan_id, org_id=project.org_id, data={"name": name}
        )
        await self.ctx.db.delete(tag)
        await self.ctx.commit()

    # -- bringing back -------------------------------------------------------------------------

    async def restore(
        self, project_id: uuid.UUID, ref: str, branch: str, *, message: str
    ) -> tuple[Scan, ScanExtras]:
        """Make a branch's next scan with the content of an earlier one, its load included.

        Raises:
            ConflictProblem: That one is the newest already, or was not read.
        """
        project = await self.history.require(project_id, Permission.HISTORY_WRITE)
        old = _read(await resolve(self.ctx.db, project_id, ref))
        line = await place(self.ctx, project_id, PushTarget(branch))
        if line.head_scan_id == old.id:
            raise ConflictProblem(
                f"Scan #{old.number} is the newest on {branch} already.",
                extra={"code": "already_newest"},
            )
        await limit_submissions(self.ctx)
        said = message.strip() or f"Bring back #{old.number}"
        load, moved = await self._load_back(project, old, line, said)
        scan = await self._new_scan(project_id, ScanSource.RESTORE, line, said)
        baseline = await accept_stack(self.ctx.db, scan, await self._stack(old), load_version=load)
        await self.ctx.audit(
            "scan.restored",
            "scan",
            scan.id,
            org_id=project.org_id,
            data={"from": old.number, "scan": scan.number, "branch": line.name},
        )
        settings = self.ctx.services.settings
        files, target = upload_path(settings, old.id), upload_path(settings, scan.id)
        kept = await asyncio.to_thread(files.is_file)
        try:
            if kept:  # its code comes back too, so it can be read and edited
                await asyncio.to_thread(shutil.copyfile, files, target)
            await self.ctx.commit()
        except BaseException:
            await self.ctx.db.rollback()
            remove_quietly(target)
            raise
        await start_evaluation(self.ctx, scan, baseline)
        if moved:
            await asyncio.to_thread(self.ctx.services.jobs.refresh_project, project_id)
        return scan, (await scan_extras(self.ctx.db, [scan]))[scan.id]

    async def _load_back(
        self, project: Project, old: Scan, branch: Branch, message: str
    ) -> tuple[DefinitionSetVersion | None, bool]:
        """Return the load version an earlier scan was recorded with, as the branch's newest.

        Returns:
            The version, ``None`` when the scan had none, and whether the branch used another.
        """
        if old.recorded_evaluation_id is None:
            return None, False
        recorded = await EvaluationRepository(self.ctx.db).get(old.recorded_evaluation_id)
        version_id = recorded.definition_set_version_id if recorded is not None else None
        then = await self.ctx.db.get(DefinitionSetVersion, version_id) if version_id else None
        if then is None:
            return None, False
        now = await load_on(self.ctx, project, branch)
        if now is not None and now.source_yaml == then.source_yaml:
            return now, False
        return await pushed_load(self.ctx, project, branch, then.source_yaml, message), True
