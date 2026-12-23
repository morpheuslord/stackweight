"""Progress events, published through Redis and replayed to late subscribers.

Each scan has a pub/sub channel and a key holding its last event. A subscriber gets the last
stored event first, so a browser that connects after a stage started still sees it, and then
every new event until the scan is done or has failed.

Interactive evaluations report on a stream of their own, named by a token the caller picks
and kept apart per caller (:func:`evaluation_stream`), with the same replay. While a scan or
an evaluation is ``evaluating``, its events carry the engine's step, counts and time left.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Final, Literal

import redis as redis_sync
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from redis.asyncio import Redis

from stackweight.load.sweep import Sweep

type Stage = Literal[
    "queued", "extracting", "parsing", "building_graph", "evaluating", "done", "failed"
]

type Step = Literal["scenario", "load", "saturation", "pricing", "sweep"]

TERMINAL_STAGES: Final = frozenset({"done", "failed"})
_PREFIX: Final = "sw:scan:"
_EVAL_PREFIX: Final = "sw:evalprogress:"
EVALUATION_RETENTION_SECONDS: Final = 600
"""How long the last event of an interactive evaluation is kept for replay."""
EVALUATION_STREAM_SECONDS: Final = 300.0
"""Longest time one interactive evaluation's subscription stays open."""
_POLL_SECONDS: Final = 1.0
MAX_STREAM_SECONDS: Final = 1800.0
"""Longest time one subscription stays open."""


class ScanEvent(BaseModel):
    """One progress report for a scan.

    Attributes:
        stage: Where the scan is.
        message: Plain words for the user. Never holds file contents or error traces.
        progress: Fraction done within the stage, when known.
        step: While evaluating, the engine's step: ``scenario``, ``load``,
            ``saturation``, ``pricing`` or ``sweep``.
        done: Steps of ``step`` done, when it has several.
        total: Steps in ``step``.
        eta_seconds: Estimated seconds left in the stage, when there is enough to go on.
        sweep: On one ``evaluating`` event of an interactive evaluation with a sweep, the
            sweep's first, coarse points, so a chart can draw the whole range while the
            rest are computed.
        at: When the event was published (UTC).
    """

    model_config = ConfigDict(extra="forbid")

    stage: Stage
    message: str = Field(max_length=500)
    progress: float | None = Field(default=None, ge=0, le=1)
    step: Step | None = None
    done: int | None = Field(default=None, ge=0)
    total: int | None = Field(default=None, ge=0)
    eta_seconds: float | None = Field(default=None, ge=0)
    sweep: Sweep | None = None
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def terminal(self) -> bool:
        """Whether no further events follow this one."""
        return self.stage in TERMINAL_STAGES


def scan_stream(scan_id: uuid.UUID) -> str:
    """Return the stream name of a scan."""
    return f"{_PREFIX}{scan_id}"


def evaluation_stream(owner: str, token: str) -> str:
    """Return the stream name of one caller's interactive evaluation.

    Args:
        owner: Who asked, such as ``user:<id>``; another caller cannot read the stream.
        token: The caller's token for the evaluation (checked by the API).
    """
    return f"{_EVAL_PREFIX}{owner}:{token}"


def _channel(stream: str) -> str:
    return f"{stream}:events"


def _last_key(stream: str) -> str:
    return f"{stream}:last"


def publish_blocking(
    client: redis_sync.Redis, stream: str, event: ScanEvent, retention_seconds: int
) -> None:
    """Publish ``event`` on ``stream`` with a synchronous client, from a worker process."""
    payload = event.model_dump_json()
    with client.pipeline(transaction=True) as pipe:
        pipe.set(_last_key(stream), payload, ex=retention_seconds)
        pipe.publish(_channel(stream), payload)
        pipe.execute()


class JobEvents:
    """Publishes and streams scan events.

    Args:
        redis: Redis client.
        retention_seconds: How long the last event of a scan is kept for replay.
    """

    def __init__(self, redis: Redis, retention_seconds: int = 86_400) -> None:
        """Keep the client and the replay window."""
        self._redis = redis
        self._retention = retention_seconds

    @property
    def retention_seconds(self) -> int:
        """How long the last event of a scan is kept for replay."""
        return self._retention

    async def publish(self, scan_id: uuid.UUID, event: ScanEvent) -> None:
        """Store ``event`` as the scan's last event and send it to current subscribers."""
        await self.publish_to(scan_stream(scan_id), event)

    async def publish_to(
        self, stream: str, event: ScanEvent, *, retention_seconds: int | None = None
    ) -> None:
        """Store ``event`` as the stream's last event and send it to current subscribers."""
        payload = event.model_dump_json()
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.set(_last_key(stream), payload, ex=retention_seconds or self._retention)
            pipe.publish(_channel(stream), payload)
            await pipe.execute()

    async def last(self, scan_id: uuid.UUID) -> ScanEvent | None:
        """Return the scan's last stored event, if it is still kept."""
        return await self.last_of(scan_stream(scan_id))

    async def last_of(self, stream: str) -> ScanEvent | None:
        """Return the stream's last stored event, if it is still kept."""
        raw = await self._redis.get(_last_key(stream))
        return _decode(raw)

    def subscribe(
        self, scan_id: uuid.UUID, *, max_seconds: float = MAX_STREAM_SECONDS
    ) -> AsyncIterator[ScanEvent]:
        """Yield the scan's events; see :meth:`subscribe_to`."""
        return self.subscribe_to(scan_stream(scan_id), max_seconds=max_seconds)

    async def subscribe_to(
        self, stream: str, *, max_seconds: float = MAX_STREAM_SECONDS
    ) -> AsyncIterator[ScanEvent]:
        """Yield the last stored event, then new events, until a terminal one.

        The channel is subscribed before the stored event is read, so no event published in
        between is lost. An event older than the one already yielded is skipped. The stream
        also ends after ``max_seconds``, so a scan whose worker died does not hold a
        connection open for ever; a client that reconnects gets the last event again.
        """
        deadline = asyncio.get_running_loop().time() + max_seconds
        pubsub = self._redis.pubsub()
        await pubsub.subscribe(_channel(stream))
        try:
            latest = await self.last_of(stream)
            if latest is not None:
                yield latest
                if latest.terminal:
                    return
            while asyncio.get_running_loop().time() < deadline:
                message = await pubsub.get_message(
                    ignore_subscribe_messages=True, timeout=_POLL_SECONDS
                )
                if message is None:
                    await asyncio.sleep(0)
                    continue
                event = _decode(message.get("data"))
                if event is None or (latest is not None and event.at < latest.at):
                    continue
                latest = event
                yield event
                if event.terminal:
                    return
        finally:
            await pubsub.unsubscribe(_channel(stream))
            await pubsub.aclose()


def _decode(raw: object) -> ScanEvent | None:
    if not isinstance(raw, bytes | str):
        return None
    try:
        return ScanEvent.model_validate_json(raw)
    except ValidationError:
        return None
