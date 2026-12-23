"""Progress of a running evaluation, sent to an event stream as it happens.

The engine calls a progress callback from the thread or process it runs in. A
:class:`ThreadReporter` hands each report to the event loop that started the evaluation; a
:class:`BlockingReporter` publishes with a synchronous Redis client from a pool process.
Both drop reports that come faster than a browser needs (:class:`~stackweight.progress.Throttle`)
and add a smoothed time left. Both also publish the sweep's first, coarse points when the
engine has them (:meth:`ThreadReporter.partial`), never throttled, so charts can draw early.
Progress is best effort: a report that cannot be sent is dropped and the evaluation goes on.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
from dataclasses import dataclass
from typing import Final, Protocol, runtime_checkable

import redis as redis_sync
import structlog

from stackweight.load.sweep import Sweep
from stackweight.progress import EtaEstimator, Progress, Throttle, describe
from stackweight_server.jobs.events import JobEvents, ScanEvent, publish_blocking

_log = structlog.get_logger(__name__)

REPORT_INTERVAL_SECONDS: Final = 0.25
"""Shortest time between two published reports of one evaluation."""


@dataclass(frozen=True, slots=True)
class ProgressTarget:
    """Where an evaluation's progress goes.

    Attributes:
        stream: The event stream (see :mod:`stackweight_server.jobs.events`).
        retention_seconds: How long its last event is kept for replay.
    """

    stream: str
    retention_seconds: int


def progress_event(progress: Progress, eta_seconds: float | None) -> ScanEvent:
    """Return the ``evaluating`` event for one report."""
    counted = progress.total > 1
    return ScanEvent(
        stage="evaluating",
        message=describe(progress),
        progress=round(min(max(progress.fraction, 0.0), 1.0), 4),
        step=progress.stage,
        done=progress.done if counted else None,
        total=progress.total if counted else None,
        eta_seconds=round(eta_seconds, 1) if eta_seconds is not None else None,
    )


@runtime_checkable
class SweepSink(Protocol):
    """A progress callback that also takes the sweep's first, coarse points."""

    def __call__(self, progress: Progress) -> None:
        """Take one progress report."""
        ...

    def partial(self, sweep: Sweep) -> None:
        """Take the sweep's first points."""
        ...


def partial_event(sweep: Sweep, fraction: float) -> ScanEvent:
    """Return the ``evaluating`` event that carries the sweep's first points."""
    return ScanEvent(
        stage="evaluating",
        message=f"Load sweep: first {len(sweep.points)} points ready",
        progress=round(min(max(fraction, 0.0), 1.0), 4),
        step="sweep",
        sweep=sweep,
    )


class ThreadReporter:
    """Publishes reports made in an executor thread through the event loop's Redis client.

    Args:
        loop: The loop that runs the evaluation's caller.
        events: The event publisher.
        target: Where the reports go.
    """

    def __init__(
        self, loop: asyncio.AbstractEventLoop, events: JobEvents, target: ProgressTarget
    ) -> None:
        """Start the clock for the time left."""
        self._loop = loop
        self._events = events
        self._target = target
        self._eta = EtaEstimator()
        self._throttle = Throttle(self._send, REPORT_INTERVAL_SECONDS)
        self._pending: list[concurrent.futures.Future[None]] = []
        self._fraction = 0.0

    def __call__(self, progress: Progress) -> None:
        """Take one report from the engine's thread."""
        self._fraction = progress.fraction
        self._throttle(progress)

    def partial(self, sweep: Sweep) -> None:
        """Publish the sweep's first points at once, from the engine's thread."""
        self._publish(partial_event(sweep, self._fraction))

    def _send(self, progress: Progress) -> None:
        self._publish(progress_event(progress, self._eta.update(progress.fraction)))

    def _publish(self, event: ScanEvent) -> None:
        self._pending = [f for f in self._pending if not f.done()]
        previous = self._pending[-1] if self._pending else None
        future = asyncio.run_coroutine_threadsafe(self._publish_after(previous, event), self._loop)
        self._pending.append(future)

    async def _publish_after(
        self, previous: concurrent.futures.Future[None] | None, event: ScanEvent
    ) -> None:
        """Publish ``event`` once the report before it has landed, so they keep their order.

        Each report is its own coroutine on the loop; without the wait, a quick sweep's first
        points could land before the report that started the sweep.
        """
        if previous is not None:
            with contextlib.suppress(Exception):
                await asyncio.wrap_future(previous)
        await self._events.publish_to(
            self._target.stream, event, retention_seconds=self._target.retention_seconds
        )

    async def drain(self) -> None:
        """Wait for reports still being sent, so none lands after the final event."""
        pending, self._pending = self._pending, []
        results = await asyncio.gather(
            *(asyncio.wrap_future(f) for f in pending), return_exceptions=True
        )
        if any(isinstance(r, Exception) for r in results):
            _log.info("progress_report_dropped", stream_kind=_kind(self._target.stream))


class BlockingReporter:
    """Publishes reports with a synchronous Redis client, from an evaluation pool process.

    Args:
        client: The process's Redis client.
        target: Where the reports go.
    """

    def __init__(self, client: redis_sync.Redis, target: ProgressTarget) -> None:
        """Start the clock for the time left."""
        self._client = client
        self._target = target
        self._eta = EtaEstimator()
        self._throttle = Throttle(self._send, REPORT_INTERVAL_SECONDS)
        self._failed = False
        self._fraction = 0.0

    def __call__(self, progress: Progress) -> None:
        """Take one report."""
        self._fraction = progress.fraction
        if not self._failed:
            self._throttle(progress)

    def partial(self, sweep: Sweep) -> None:
        """Publish the sweep's first points at once."""
        if not self._failed:
            self._publish(partial_event(sweep, self._fraction))

    def _send(self, progress: Progress) -> None:
        self._publish(progress_event(progress, self._eta.update(progress.fraction)))

    def _publish(self, event: ScanEvent) -> None:
        try:
            publish_blocking(
                self._client, self._target.stream, event, self._target.retention_seconds
            )
        except redis_sync.RedisError as exc:
            self._failed = True
            _log.info(
                "progress_report_dropped",
                stream_kind=_kind(self._target.stream),
                error_type=type(exc).__name__,
            )


def _kind(stream: str) -> str:
    """Name the kind of stream for the log, without the ids in it."""
    return "scan" if stream.startswith("sw:scan:") else "evaluation"
