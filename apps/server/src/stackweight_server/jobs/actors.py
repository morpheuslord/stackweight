"""Dramatiq actors. Each runs its job in a fresh event loop with its own connections."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable

import dramatiq

from stackweight_server.evaluation.evaluator import ScenarioEvaluator
from stackweight_server.jobs.broker import DEFAULT_QUEUE, JobQueue
from stackweight_server.jobs.evaluate_job import run_evaluate
from stackweight_server.jobs.parse_job import run_parse
from stackweight_server.jobs.reprice_job import run_reprice
from stackweight_server.jobs.runtime import JobRuntime, default_evaluator
from stackweight_server.settings import Settings


def register_actors(
    broker: dramatiq.Broker,
    settings: Settings,
    evaluator: ScenarioEvaluator | None = None,
) -> dict[str, dramatiq.Actor[..., None]]:
    """Declare the parse, evaluation and reprice actors on ``broker``.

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

    return {
        "parse_upload": dramatiq.actor(
            actor_name="parse_upload",
            queue_name=DEFAULT_QUEUE,
            broker=broker,
            time_limit=settings.parse_timeout_seconds * 1000,
        )(parse_upload),
        "evaluate_scenario": dramatiq.actor(
            actor_name="evaluate_scenario", queue_name=DEFAULT_QUEUE, broker=broker
        )(evaluate_scenario),
        "reprice_baselines": dramatiq.actor(
            actor_name="reprice_baselines", queue_name=DEFAULT_QUEUE, broker=broker
        )(reprice_baselines),
    }
