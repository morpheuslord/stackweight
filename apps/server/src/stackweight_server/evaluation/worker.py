"""Interactive evaluation in a process pool.

The engines are synchronous and CPU-bound, so the API runs interactive evaluations in a
:class:`~concurrent.futures.ProcessPoolExecutor` of ``eval_workers`` processes. Each process
builds its own evaluator once, in :func:`init_worker` (the built-in catalog and benchmark
library, and a synchronous Postgres price source with its own connection and cache), and
:func:`evaluate_in_worker` uses it for every call. Arguments and results cross the process
boundary as pickled Pydantic models.

Processes are started with ``spawn``, so a worker never inherits the API's event loop,
threads or open connections.
"""

from __future__ import annotations

import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor

import redis as redis_sync

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.load.upsize import ClassSuggestion
from stackweight.models.parsed_stack import ParsedStack
from stackweight_server.evaluation.evaluator import (
    EvaluationInputs,
    EvaluationOutput,
    ScenarioEvaluator,
)
from stackweight_server.evaluation.progress import BlockingReporter, ProgressTarget
from stackweight_server.evaluation.scenario import ScenarioSpec
from stackweight_server.settings import Settings


class _WorkerState:
    """This process's evaluator and settings, set once by :func:`init_worker`."""

    evaluator: ScenarioEvaluator | None = None
    settings: Settings | None = None
    redis: redis_sync.Redis | None = None

    def progress_client(self) -> redis_sync.Redis | None:
        """Return this process's Redis client for progress reports, made when first needed."""
        if self.redis is None and self.settings is not None:
            self.redis = redis_sync.Redis.from_url(
                str(self.settings.redis_url), socket_timeout=2.0, socket_connect_timeout=2.0
            )
        return self.redis


_STATE = _WorkerState()


def init_worker(settings: Settings) -> None:
    """Build this process's evaluator; the pool calls this once per process."""
    from stackweight_server.jobs.runtime import default_evaluator

    _STATE.evaluator = default_evaluator(settings)
    _STATE.settings = settings


def evaluate_in_worker(
    stack: ParsedStack,
    spec: ScenarioSpec,
    adjustments: PricingAdjustments,
    inputs: EvaluationInputs,
    with_sweep: bool,
    progress: ProgressTarget | None = None,
) -> EvaluationOutput:
    """Evaluate with this process's evaluator; reports go to ``progress`` when given.

    Raises:
        RuntimeError: The process was not started by :func:`process_pool`.
    """
    evaluator = _STATE.evaluator
    if evaluator is None:
        msg = "the evaluation worker was not initialised"
        raise RuntimeError(msg)
    client = _STATE.progress_client() if progress is not None else None
    if progress is None or client is None:
        return evaluator.evaluate(stack, spec, adjustments, inputs, with_sweep=with_sweep)
    return evaluator.evaluate(
        stack,
        spec,
        adjustments,
        inputs,
        with_sweep=with_sweep,
        progress=BlockingReporter(client, progress),
    )


def suggest_in_worker(
    stack: ParsedStack,
    spec: ScenarioSpec,
    adjustments: PricingAdjustments,
    inputs: EvaluationInputs,
    address: str,
    dimension: str | None,
    target: float,
) -> ClassSuggestion:
    """Suggest a bigger class with this process's evaluator.

    Raises:
        RuntimeError: The process was not started by :func:`process_pool`.
    """
    evaluator = _STATE.evaluator
    if evaluator is None:
        msg = "the evaluation worker was not initialised"
        raise RuntimeError(msg)
    return evaluator.suggest_class(
        stack, spec, adjustments, inputs, address, dimension=dimension, target=target
    )


def process_pool(settings: Settings) -> ProcessPoolExecutor:
    """Return the interactive evaluation pool; processes start when first needed."""
    return ProcessPoolExecutor(
        max_workers=settings.eval_workers or os.cpu_count() or 1,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=init_worker,
        initargs=(settings,),
    )
