"""Scan progress events, published through Redis and replayed to late subscribers.

Each scan has a pub/sub channel and a key holding its last event. A subscriber gets the last
stored event first, so a browser that connects after a stage started still sees it, and then
every new event until the scan is done or has failed.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from redis.asyncio import Redis

type Stage = Literal[
    "queued", "extracting", "parsing", "building_graph", "evaluating", "done", "failed"
]

TERMINAL_STAGES: Final = frozenset({"done", "failed"})
_PREFIX: Final = "sw:scan:"
_POLL_SECONDS: Final = 1.0
MAX_STREAM_SECONDS: Final = 1800.0
"""Longest time one subscription stays open."""


class ScanEvent(BaseModel):
    """One progress report for a scan.

    Attributes:
        stage: Where the scan is.
        message: Plain words for the user. Never holds file contents or error traces.
        progress: Fraction done within the stage, when known.
        at: When the event was published (UTC).
    """

    model_config = ConfigDict(extra="forbid")

    stage: Stage
    message: str = Field(max_length=500)
    progress: float | None = Field(default=None, ge=0, le=1)
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def terminal(self) -> bool:
        """Whether no further events follow this one."""
        return self.stage in TERMINAL_STAGES


def _channel(scan_id: uuid.UUID) -> str:
    return f"{_PREFIX}{scan_id}:events"


def _last_key(scan_id: uuid.UUID) -> str:
    return f"{_PREFIX}{scan_id}:last"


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

    async def publish(self, scan_id: uuid.UUID, event: ScanEvent) -> None:
        """Store ``event`` as the scan's last event and send it to current subscribers."""
        payload = event.model_dump_json()
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.set(_last_key(scan_id), payload, ex=self._retention)
            pipe.publish(_channel(scan_id), payload)
            await pipe.execute()

    async def last(self, scan_id: uuid.UUID) -> ScanEvent | None:
        """Return the scan's last stored event, if it is still kept."""
        raw = await self._redis.get(_last_key(scan_id))
        return _decode(raw)

    async def subscribe(
        self, scan_id: uuid.UUID, *, max_seconds: float = MAX_STREAM_SECONDS
    ) -> AsyncIterator[ScanEvent]:
        """Yield the last stored event, then new events, until a terminal one.

        The channel is subscribed before the stored event is read, so no event published in
        between is lost. An event older than the one already yielded is skipped. The stream
        also ends after ``max_seconds``, so a scan whose worker died does not hold a
        connection open for ever; a client that reconnects gets the last event again.
        """
        deadline = asyncio.get_running_loop().time() + max_seconds
        pubsub = self._redis.pubsub()
        await pubsub.subscribe(_channel(scan_id))
        try:
            latest = await self.last(scan_id)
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
            await pubsub.unsubscribe(_channel(scan_id))
            await pubsub.aclose()


def _decode(raw: object) -> ScanEvent | None:
    if not isinstance(raw, bytes | str):
        return None
    try:
        return ScanEvent.model_validate_json(raw)
    except ValidationError:
        return None
