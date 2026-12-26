"""Dramatiq actors. Each runs its job in a fresh event loop with its own connections."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable

import dramatiq

from stackweight_server.alerts.watch import look_at_all
from stackweight_server.evaluation.evaluator import ScenarioEvaluator
from stackweight_server.jobs.broker import DEFAULT_QUEUE, JobQueue
from stackweight_server.jobs.change_job import run_change, run_compare_scan
from stackweight_server.jobs.evaluate_job import run_evaluate
from stackweight_server.jobs.history_job import run_refresh_history, run_refresh_project
from stackweight_server.jobs.parse_job import run_parse
from stackweight_server.jobs.reprice_job import run_reprice
from stackweight_server.jobs.runtime import JobRuntime, default_evaluator
from stackweight_server.settings import Settings


def register_actors(
    broker: dramatiq.Broker,
    settings: Settings,
    evaluator: ScenarioEvaluator | None = None,
) -> dict[str, dramatiq.Actor[..., None]]:
    """Declare the parse, evaluation, comparison and refresh actors on ``broker``.

    Args:
        broker: The broker the worker consumes from.
        settings: Configuration.
        evaluator: The engine; the built-in catalog over the price table when omitted.

    Returns:
        The actors by name.
    """
    engine = evaluator or default_evaluator(settings)
    queue = JobQueue(broker)

    def run(job: Callable[[JobRuntime], Awaitable[None]]) -> None:
        async def main() -> None:
            async with JobRuntime.open(settings, queue, engine) as rt:
                await job(rt)

        asyncio.run(main())

    def parse_upload(scan_id: str) -> None:
        run(lambda rt: run_parse(rt, uuid.UUID(scan_id)))

    def evaluate_scenario(scenario_id: str, with_sweep: bool) -> None:
        run(lambda rt: run_evaluate(rt, uuid.UUID(scenario_id), with_sweep=with_sweep))

    async def reprice(rt: JobRuntime, provider: str) -> None:
        await run_reprice(rt, provider)

    def reprice_baselines(provider: str) -> None:
        run(lambda rt: reprice(rt, provider))

    async def refresh(rt: JobRuntime, project_id: uuid.UUID) -> None:
        await run_refresh_project(rt, project_id)

    async def refresh_all(rt: JobRuntime) -> None:
        await run_refresh_history(rt)

    async def look(rt: JobRuntime) -> None:
        await look_at_all(rt.sessionmaker)

    def check_alerts() -> None:
        run(look)

    def compare_scan(scan_id: str) -> None:
        run(lambda rt: run_compare_scan(rt, uuid.UUID(scan_id)))

    def compute_change(change_id: str) -> None:
        run(lambda rt: run_change(rt, uuid.UUID(change_id)))

    def refresh_project(project_id: str) -> None:
        run(lambda rt: refresh(rt, uuid.UUID(project_id)))

    def refresh_history() -> None:
        run(refresh_all)

    plain: dict[str, Callable[..., None]] = {
        "evaluate_scenario": evaluate_scenario,
        "reprice_baselines": reprice_baselines,
        "compare_scan": compare_scan,
        "compute_change": compute_change,
        "refresh_project": refresh_project,
        "refresh_history": refresh_history,
        "check_alerts": check_alerts,
    }
    return {
        "parse_upload": dramatiq.actor(
            actor_name="parse_upload",
            queue_name=DEFAULT_QUEUE,
            broker=broker,
            time_limit=settings.parse_timeout_seconds * 1000,
        )(parse_upload),
        **{
            name: dramatiq.actor(actor_name=name, queue_name=DEFAULT_QUEUE, broker=broker)(job)
            for name, job in plain.items()
        },
    }
