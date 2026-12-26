"""The deployments of a project: what the newest scan holds and how its parts fit together."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Mapping, Sequence
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from stackweight.history.measure import minus
from stackweight.history.measure import total as sum_of
from stackweight.models.parsed_stack import Deployment, ParsedStack
from stackweight.timeline.scales import Scales
from stackweight_server.db.models import DeploymentSettings, Scan
from stackweight_server.evaluation.cache import OutputCache
from stackweight_server.evaluation.evaluator import EvaluationOutput
from stackweight_server.evaluation.store import (
    EngineStopped,
    EvaluationInputError,
    Evaluations,
    output_of,
    spec_of,
)
from stackweight_server.history import engine
from stackweight_server.history.comparing import Comparisons
from stackweight_server.history.crossings import crossings_of, is_in
from stackweight_server.history.figures import by_address, total_of
from stackweight_server.history.views import (
    CloudCrossing,
    CopyOut,
    DeploymentOut,
    DeploymentsOut,
    DeploymentUse,
    OverlapChoice,
    OverlapOut,
    SystemSettingsBody,
)
from stackweight_server.problems import (
    ConflictProblem,
    ServiceUnavailableProblem,
    UnprocessableProblem,
)
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.scans import EvaluationRepository, ScenarioRepository
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.history import HistoryService
from stackweight_server.services.scans import ScanService
from stackweight_server.services.scenarios import parse_if_match


def _belongs(stack: ParsedStack, address: str, owners: Mapping[str, str | None]) -> str | None:
    """Return the deployment an address of an estimate belongs to.

    Parts that the engine adds to a resource are named after it: ``address#part``.
    """
    if len(stack.deployments) == 1:
        return stack.deployments[0].name
    return owners.get(address) or owners.get(address.partition("#")[0])


def _costs(
    stack: ParsedStack, output: EvaluationOutput, crossings: Sequence[CloudCrossing]
) -> dict[str, Decimal]:
    """Return the monthly cost of each live deployment.

    What belongs to none is left out, and so is the data between two clouds, which has a row of
    its own.
    """
    owners = {r.address: r.deployment for r in stack.resources}
    resources = {r.address: r for r in stack.resources}
    own = [i for i in output.estimate.line_items if not is_in(i, crossings, resources)]
    estimate = output.estimate.model_copy(update={"line_items": own})
    out: dict[str, Decimal] = {}
    for address, usd in by_address(estimate).items():
        name = _belongs(stack, address, owners)
        if name is not None:
            out[name] = out.get(name, Decimal(0)) + usd
    return out


def _uses(stack: ParsedStack, labels: Mapping[str, str]) -> dict[str, list[DeploymentUse]]:
    owners = {r.address: r.deployment for r in stack.resources}
    out: dict[str, dict[str, DeploymentUse]] = {}
    for link in stack.links:
        source, target = owners.get(link.source), owners.get(link.target)
        if source is None or target is None or source == target:
            continue
        out.setdefault(source, {})[link.target] = DeploymentUse(
            deployment=target, address=link.target, label=labels.get(link.target, link.target)
        )
    return {name: list(found.values()) for name, found in out.items()}


def _overlaps(
    stack: ParsedStack, labels: Mapping[str, str], costs: Mapping[str, Decimal]
) -> list[OverlapOut]:
    owners = {r.address: r.deployment or "" for r in stack.resources}
    return [
        OverlapOut(
            address=o.address,
            label=labels.get(o.address, o.address),
            owner=owners.get(o.address, ""),
            choices=[
                OverlapChoice(deployment=owners.get(a, ""), address=a)
                for a in (o.address, *o.others)
            ],
            reason=o.reason,
            decided=o.decided,
            usd=costs.get(o.address),
        )
        for o in stack.overlaps
    ]


def _scaling(stack: ParsedStack, scales: Sequence[Scales]) -> dict[str, list[Scales]]:
    """Return the parts that scale by the deployment that declares them."""
    owners = {r.address: r.deployment for r in stack.resources}
    alone = stack.deployments[0].name if len(stack.deployments) == 1 else ""
    out: dict[str, list[Scales]] = {}
    for one in scales:
        out.setdefault(owners.get(one.address) or alone, []).append(one)
    return out


class DeploymentService:
    """Deployment endpoints. Every method checks permissions first.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and the engine runner."""
        self.ctx = ctx
        self.history = HistoryService(ctx)
        services = ctx.services
        self.runner = Evaluations(
            ctx.db,
            services.evaluator,
            services.eval_executor,
            cache=OutputCache(services.redis, services.settings.evaluation_cache_minutes * 60),
        )

    async def get(self, project_id: uuid.UUID, branch: str) -> DeploymentsOut:
        """Return the deployments of a branch's newest scan, under the settings there are now.

        Raises:
            NotFoundProblem: The project has no such branch.
        """
        await self.history.require(project_id, Permission.SCAN_READ)
        line = await self.history.branch(project_id, branch)
        row = await self.ctx.db.get(DeploymentSettings, project_id)
        settings = SystemSettingsBody.model_validate(row.document) if row else SystemSettingsBody()
        version = row.version if row is not None else 0
        scan = await self.ctx.db.get(Scan, line.head_scan_id) if line.head_scan_id else None
        if scan is None:
            return DeploymentsOut(
                scan_id=None,
                number=None,
                read_at=None,
                version=version,
                settings=settings,
                deployments=[],
                overlaps=[],
                crossings=[],
                shared_usd=None,
                total_usd=None,
            )
        _, stack = await self.runner.stack_of(scan)
        stack = await asyncio.to_thread(engine.arrange, stack, settings)
        output = await self._latest(scan)
        labels = engine.labels_of(stack.resources)
        costs = by_address(output.estimate) if output is not None else {}
        crossings = (
            crossings_of(output.estimate, output.load, {r.address: r for r in stack.resources})
            if output is not None
            else []
        )
        totals: dict[str, Decimal | None] = {}
        scaling: dict[str, list[Scales]] = {}
        shared: Decimal | None = None
        total = total_of(output.estimate) if output is not None else None
        if output is not None:
            own = await asyncio.to_thread(_costs, stack, output, crossings)
            totals.update(own)
            if total is not None:
                apart = [*own.values(), *(c.usd for c in crossings if c.usd is not None)]
                shared = minus(total, sum_of(apart))
            scaling = _scaling(stack, output.scaling)
            copies = await self._copies(scan)
            totals.update({name: total_of(o.estimate) for name, (_, o) in copies.items()})
            scaling |= {name: o.scaling for name, (_, o) in copies.items()}
        uses = _uses(stack, labels)
        shown = [
            self._deployment(
                d, stack, settings, totals, uses, scaling, estimated=output is not None
            )
            for d in stack.deployments
        ]
        return DeploymentsOut(
            scan_id=scan.id,
            number=scan.number,
            read_at=scan.created_at,
            version=version,
            settings=settings,
            deployments=shown,
            overlaps=_overlaps(stack, labels, costs),
            crossings=crossings,
            shared_usd=shared,
            total_usd=total,
        )

    @staticmethod
    def _deployment(
        d: Deployment,
        stack: ParsedStack,
        settings: SystemSettingsBody,
        totals: Mapping[str, Decimal | None],
        uses: Mapping[str, list[DeploymentUse]],
        scaling: Mapping[str, list[Scales]],
        *,
        estimated: bool,
    ) -> DeploymentOut:
        alone = len(stack.deployments) == 1
        count = sum(
            r.mode == "managed" and (alone or r.deployment == d.name) for r in stack.resources
        )
        return DeploymentOut(
            name=d.name,
            root=d.root,
            framework=d.framework,
            providers=d.providers,
            platform=d.platform,
            cluster=settings.clusters.get(d.name),
            role=d.role,
            copy_of=d.copy_of,
            kept_from=d.kept_from,
            resources=count,
            total_usd=totals.get(d.name, Decimal(0) if not count and estimated else None),
            uses=uses.get(d.name, []),
            scaling=scaling.get(d.name, []),
        )

    async def _latest(self, scan: Scan) -> EvaluationOutput | None:
        """Return the newest evaluation of a scan as it is, before anybody edits a scenario."""
        baseline = await ScenarioRepository(self.ctx.db).baseline_for_scan(scan.id)
        if baseline is None:
            return None
        record = await EvaluationRepository(self.ctx.db).latest_for_scenario(baseline.id)
        return await asyncio.to_thread(output_of, record) if record is not None else None

    async def _copies(self, scan: Scan) -> dict[str, tuple[ParsedStack, EvaluationOutput]]:
        baseline = await ScenarioRepository(self.ctx.db).baseline_for_scan(scan.id)
        if baseline is None:
            return {}
        try:
            return await self.runner.evaluate_copies(scan, spec_of(baseline))
        except EvaluationInputError as exc:
            raise ConflictProblem(f"The copies cannot be evaluated: {exc}.") from exc
        except EngineStopped as exc:
            raise ServiceUnavailableProblem(
                "The estimate stopped before it was finished. Try again."
            ) from exc

    async def put(
        self, project_id: uuid.UUID, body: SystemSettingsBody, if_match: str | None
    ) -> DeploymentsOut:
        """Replace the settings and have the scans people watch worked out again.

        Raises:
            PreconditionRequiredProblem: There is no ``If-Match``.
            ConflictProblem: Somebody changed the settings since; ``version`` is the one now.
            UnprocessableProblem: A deployment would be a copy of itself, or nothing would be
                left that is live.
        """
        project = await self.history.require(project_id, Permission.PROJECT_SETTINGS_UPDATE)
        expected = parse_if_match(if_match, "settings")
        main = await self.history.repo.main(project_id)
        await self._check(main.head_scan_id, body)
        document = body.model_dump(mode="json")
        if expected == 0:
            made = await self.ctx.db.execute(
                insert(DeploymentSettings)
                .values(
                    project_id=project_id,
                    document=document,
                    version=1,
                    updated_by=self.ctx.principal.person_id,
                )
                .on_conflict_do_nothing(index_elements=[DeploymentSettings.project_id])
                .returning(DeploymentSettings.version)
            )
        else:
            made = await self.ctx.db.execute(
                update(DeploymentSettings)
                .where(
                    DeploymentSettings.project_id == project_id,
                    DeploymentSettings.version == expected,
                )
                .values(
                    document=document,
                    version=DeploymentSettings.version + 1,
                    updated_by=self.ctx.principal.person_id,
                )
                .returning(DeploymentSettings.version)
                .execution_options(synchronize_session=False)
            )
        version = made.scalar_one_or_none()
        if version is None:
            now = await self.ctx.db.scalar(
                select(DeploymentSettings.version).where(
                    DeploymentSettings.project_id == project_id
                )
            )
            raise ConflictProblem(
                "Somebody changed these settings since you read them. Load them again.",
                extra={"code": "version_conflict", "version": now or 0},
            )
        shown = main.name
        await self._relabel(project_id, body)
        await self.ctx.audit(
            "project.deployments.updated",
            "project",
            project_id,
            org_id=project.org_id,
            data={"version": version, "roles": dict(body.roles), "owners": len(body.owners)},
        )
        await self.ctx.commit()
        self.ctx.db.expire_all()
        await asyncio.to_thread(self.ctx.services.jobs.refresh_project, project_id)
        return await self.get(project_id, shown)

    async def _check(self, head: uuid.UUID | None, body: SystemSettingsBody) -> None:
        selves = [name for name, of in body.copy_of.items() if name == of]
        if selves:
            raise UnprocessableProblem(
                f"{selves[0]} cannot be a copy of itself.", extra={"code": "copy_of_itself"}
            )
        scan = await self.ctx.db.get(Scan, head) if head is not None else None
        names = [d.name for d in self._known(scan)] if scan is not None else []
        if names and all(body.roles.get(n) == "copy" for n in names):
            raise UnprocessableProblem(
                "At least one deployment has to be part of the live system.",
                extra={"code": "nothing_live"},
            )

    @staticmethod
    def _known(scan: Scan) -> list[Deployment]:
        found = (scan.system or {}).get("deployments") or []
        return [Deployment.model_validate(d) for d in found]

    async def _relabel(self, project_id: uuid.UUID, body: SystemSettingsBody) -> None:
        """Show the new roles on the scans people watch; older scans keep what they had."""
        watched = await self.history.repo.watched(project_id)
        for scan in (await self.history.repo.scans(watched.keys())).values():
            deployments = []
            for d in self._known(scan):
                role = body.roles.get(d.name, "live")
                copy_of = body.copy_of.get(d.name) if role == "copy" else None
                new = d.model_copy(update={"role": role, "copy_of": copy_of})
                deployments.append(new.model_dump(mode="json"))
            scan.system = {**(scan.system or {}), "deployments": deployments}

    async def copies(self, scan_id: uuid.UUID) -> list[CopyOut]:
        """Return the total and the load of each copy in a scan.

        Raises:
            NotFoundProblem: The scan does not exist or the caller cannot read it.
        """
        scan = await ScanService(self.ctx).require_scan(scan_id, Permission.SCAN_READ)
        baseline = await ScenarioRepository(self.ctx.db).baseline_for_scan(scan.id)
        if baseline is None:
            return []
        spec = spec_of(baseline)
        found = await self._copies(scan)
        load = await Comparisons(self.ctx.db, self.runner).compiled_load(scan, spec)
        out = []
        for name, (stack, output) in found.items():
            d = next(x for x in stack.deployments if x.name == name)
            out.append(
                CopyOut(
                    name=name,
                    framework=d.framework,
                    copy_of=d.copy_of,
                    total_usd=total_of(output.estimate),
                    coverage=output.estimate.coverage.score,
                    resources=sum(r.mode == "managed" for r in stack.resources),
                    capacity=await asyncio.to_thread(
                        engine.capacity,
                        output.estimate,
                        output.load,
                        load,
                        spec.load_inputs,
                        stack.resources,
                    ),
                )
            )
        return out
