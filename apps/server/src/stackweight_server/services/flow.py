"""Following one action of the load definition through every deployment."""

from __future__ import annotations

import asyncio
import math
import uuid
from collections.abc import Sequence
from typing import Final

from stackweight.load.definitions import CompiledDefinitions
from stackweight_server.evaluation.cache import OutputCache
from stackweight_server.evaluation.store import (
    EngineStopped,
    EvaluationInputError,
    Evaluations,
    spec_of,
)
from stackweight_server.history import engine
from stackweight_server.history.comparing import Comparisons
from stackweight_server.history.views import FlowOut
from stackweight_server.problems import (
    ConflictProblem,
    NotFoundProblem,
    ServiceUnavailableProblem,
    UnprocessableProblem,
)
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.scans import ScenarioRepository
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.scans import ScanService

MOST: Final = 1e15
"""The largest number to try: more than any system does, and far from where figures overflow."""


def _values(changes: Sequence[str], load: CompiledDefinitions) -> dict[str, float]:
    """Read ``name=value`` pairs.

    Raises:
        UnprocessableProblem: A pair is no driver of the load definition, or no number from 0
            to :data:`MOST`.
    """
    out: dict[str, float] = {}
    for pair in changes:
        name, _, text = pair.partition("=")
        name = name.strip().removeprefix("drivers.")
        try:
            value = float(text)
        except ValueError:
            value = math.nan
        if name not in load.doc.drivers or not 0 <= value <= MOST:
            raise UnprocessableProblem(
                f"Set a number of the load definition as name=value, not {pair[:100]!r}.",
                extra={"code": "bad_value"},
            )
        out[name] = value
    return out


class FlowService:
    """The request flow endpoint. It checks permissions first.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and the engine runner."""
        self.ctx = ctx
        services = ctx.services
        self.runner = Evaluations(
            ctx.db,
            services.evaluator,
            services.eval_executor,
            cache=OutputCache(services.redis, services.settings.evaluation_cache_minutes * 60),
        )

    async def flow(
        self, scan_id: uuid.UUID, action: str | None, scale: float, changes: list[str]
    ) -> FlowOut:
        """Return everything one action sets off in a scan, under its baseline.

        Raises:
            NotFoundProblem: The scan or the action does not exist.
            ConflictProblem: The project has no load definition, or it does not fit the scan.
            UnprocessableProblem: ``changes`` names no number of the load definition.
        """
        scan = await ScanService(self.ctx).require_scan(scan_id, Permission.SCAN_READ)
        baseline = await ScenarioRepository(self.ctx.db).baseline_for_scan(scan.id)
        if baseline is None:
            raise ConflictProblem("The scan has not been read yet.", extra={"code": "not_read"})
        spec = await self.runner.with_project_defaults(scan, spec_of(baseline))
        try:
            load = await Comparisons(self.ctx.db, self.runner).compiled_load(scan, spec)
            if load is None:
                raise ConflictProblem(
                    "The project has no load definition, so there is nothing to follow.",
                    extra={"code": "no_load"},
                )
            values = {**spec.load_inputs.driver_values, **_values(changes, load)}
            inputs = spec.load_inputs.model_copy(update={"driver_values": values})
            spec = spec.model_copy(update={"load_inputs": inputs})
            done = await self.runner.evaluate(scan, spec, scenario_id=None)
            _, stack = await self.runner.stack_of(scan)
        except EvaluationInputError as exc:
            raise ConflictProblem(
                f"The load definition does not fit this scan: {exc}.",
                extra={"code": "not_estimated"},
            ) from exc
        except EngineStopped as exc:
            raise ServiceUnavailableProblem(
                "The estimate stopped before it was finished. Try again."
            ) from exc
        try:
            found = await asyncio.to_thread(
                engine.flow,
                done.output.estimate,
                done.output.load,
                action,
                scale,
                stack,
                load,
                inputs,
            )
        except ValueError as exc:
            raise NotFoundProblem(
                f"The load definition has no action {action}."
                if action is not None
                else "The load definition has no action.",
                extra={"code": "action_not_found"},
            ) from exc
        return FlowOut.model_validate(found.model_dump())
