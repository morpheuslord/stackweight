"""Interactive evaluation in a process pool.

The engines are synchronous and CPU-bound, so the API runs interactive evaluations in a
:class:`~concurrent.futures.ProcessPoolExecutor` of ``eval_workers`` processes. Each process
builds its own evaluator once, in :func:`init_worker` (the built-in catalog and benchmark
library, and a synchronous Postgres price source with its own connection and cache), and
:func:`evaluate_in_worker` uses it for every call. Arguments and results cross the process
boundary as pickled Pydantic models.

Processes are started with ``spawn``, so a worker never inherits the API's event loop,
threads or open connections.

A process that dies (the kernel's out-of-memory killer is the usual cause) breaks a
``ProcessPoolExecutor`` for good. :class:`EvaluationPool` wraps the executor so the API can
replace a broken one and carry on: :meth:`EvaluationPool.recover` swaps in a new executor
once per breakage and logs how the processes ended.
"""

from __future__ import annotations

import functools
import logging
import multiprocessing
import os
import signal
import threading
import time
from collections.abc import Callable
from concurrent.futures import Executor, Future, ProcessPoolExecutor
from typing import Any, Final

import redis as redis_sync

from stackweight.collector import collect_rarely
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.history.model import Change
from stackweight.load.upsize import ClassSuggestion
from stackweight.models.parsed_stack import ParsedStack
from stackweight_server.evaluation.evaluator import (
    EvaluationInputs,
    EvaluationOutput,
    RecordedVersion,
    ScenarioEvaluator,
)
from stackweight_server.evaluation.progress import BlockingReporter, ProgressTarget
from stackweight_server.evaluation.scenario import ScenarioSpec
from stackweight_server.settings import Settings

EXIT_CODE_WAIT_S: Final = 0.5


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
    if multiprocessing.parent_process() is not None:
        collect_rarely()


def sendable[**P, T](call: Callable[P, T]) -> Callable[P, T]:
    """Make sure an error raised in a pool process can reach the API process.

    An exception crosses over as its class and arguments. When the class cannot be made from
    them again, Python takes the whole pool for broken and stops every process, along with the
    evaluations of everybody else. Such an error is sent as a plain :class:`RuntimeError`.
    """

    @functools.wraps(call)
    def run(*args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return call(*args, **kwargs)
        except Exception as exc:
            try:
                type(exc)(*exc.args)
            except Exception:  # whatever keeps it from being made again
                msg = f"{type(exc).__name__}: {exc}"
                raise RuntimeError(msg) from exc
            raise

    return run


@sendable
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


@sendable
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


@sendable
def explain_in_worker(before: RecordedVersion, after: RecordedVersion, same_inputs: bool) -> Change:
    """Compare two versions with this process's evaluator.

    Raises:
        RuntimeError: The process was not started by :func:`process_pool`.
    """
    evaluator = _STATE.evaluator
    if evaluator is None:
        msg = "the evaluation worker was not initialised"
        raise RuntimeError(msg)
    return evaluator.explain(before, after, same_inputs=same_inputs)


_LOG = logging.getLogger(__name__)


def exit_description(code: int | None) -> str:
    """Describe a process exit code in words, such as ``killed by SIGKILL``."""
    if code is None:
        return "still running"
    if code < 0:
        try:
            name = signal.Signals(-code).name
        except ValueError:
            name = f"signal {-code}"
        return f"killed by {name}"
    return f"exited with code {code}"


def exit_codes(executor: ProcessPoolExecutor) -> dict[int, int | None]:
    """Return the exit code of each process the executor started, by process id.

    A negative code is the signal that ended the process (``-9``: SIGKILL, which is what the
    kernel's out-of-memory killer sends).
    """
    processes: dict[int, Any] | None = getattr(executor, "_processes", None)
    return {pid: process.exitcode for pid, process in dict(processes or {}).items()}


def _settled_exit_codes(executor: ProcessPoolExecutor) -> dict[int, int | None]:
    """Return the exit codes once a process has one, or after a short wait.

    An executor is marked broken when a process's pipe closes, which on a busy host is a
    moment before the system reports how the process ended.
    """
    deadline = time.monotonic() + EXIT_CODE_WAIT_S
    codes = exit_codes(executor)
    while codes and all(c is None for c in codes.values()) and time.monotonic() < deadline:
        time.sleep(0.01)
        codes = exit_codes(executor)
    return codes


def is_broken(executor: ProcessPoolExecutor) -> bool:
    """Return whether the executor refuses new work because a process died."""
    return bool(getattr(executor, "_broken", False))


class EvaluationPool(Executor):
    """A process pool that can be replaced after one of its processes dies.

    Work goes to the current :class:`~concurrent.futures.ProcessPoolExecutor`. After it
    breaks, :meth:`recover` replaces it; callers pass the executor that failed them, so a
    breakage seen by many requests at once is recovered once.

    Args:
        factory: Makes a new executor.
    """

    def __init__(self, factory: Callable[[], ProcessPoolExecutor]) -> None:
        """Make the first executor; its processes start when first needed."""
        self._factory = factory
        self._lock = threading.Lock()
        self._current = factory()
        self.restarts = 0

    @property
    def current(self) -> ProcessPoolExecutor:
        """The executor new work goes to."""
        return self._current

    @property
    def broken(self) -> bool:
        """Whether the current executor is broken and not yet replaced."""
        return is_broken(self._current)

    def submit[**P, T](self, fn: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> Future[T]:
        """Run ``fn`` in the current executor."""
        return self._current.submit(fn, *args, **kwargs)

    def recover(self, failed: ProcessPoolExecutor) -> bool:
        """Replace ``failed`` with a new executor, unless that was done already.

        Returns:
            Whether this call replaced it.
        """
        with self._lock:
            if failed is not self._current:
                return False
            codes = _settled_exit_codes(failed)
            ended = ", ".join(
                f"process {pid} {exit_description(code)}"
                for pid, code in sorted(codes.items())
                if code is not None
            )
            _LOG.error(
                "An evaluation process stopped unexpectedly (%s); starting new processes. "
                "Killed by SIGKILL usually means the container or host ran out of memory.",
                ended or "no exit codes",
                extra={"exit_codes": codes},
            )
            failed.shutdown(wait=False, cancel_futures=True)
            self._current = self._factory()
            self.restarts += 1
            return True

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        """Shut the current executor down."""
        self._current.shutdown(wait=wait, cancel_futures=cancel_futures)


def process_pool(settings: Settings) -> EvaluationPool:
    """Return the interactive evaluation pool; processes start when first needed."""
    return EvaluationPool(
        lambda: ProcessPoolExecutor(
            max_workers=settings.eval_workers or os.cpu_count() or 1,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=init_worker,
            initargs=(settings,),
        )
    )
