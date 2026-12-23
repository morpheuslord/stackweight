"""Results of unsaved evaluations, kept in Redis for a while by input hash.

A saved scenario's evaluation is stored in the database. An unsaved one (an edit in the
workspace, or the load sweep the charts ask for) is not, so asking again would compute it
again. :class:`OutputCache` keeps each such result, compressed, under its input hash, which
covers the stack, the scenario, the pricing adjustments, the active price snapshots, the
definition set, the project's benchmarks and the engine version: a changed input or a new
price download gives another key, so a kept result is never out of date. The cache is best
effort: a Redis error is logged and the evaluation is computed as if nothing was kept.
"""

from __future__ import annotations

import asyncio
import zlib
from typing import Final

import structlog
from pydantic import ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from stackweight_server.evaluation.evaluator import EvaluationOutput

__all__ = ["CACHE_PREFIX", "MAX_CACHED_BYTES", "OutputCache"]

_log = structlog.get_logger(__name__)

CACHE_PREFIX: Final = "sw:evalcache:"
MAX_CACHED_BYTES: Final = 16 * 1024 * 1024
"""Results larger than this, compressed, are not kept."""
_THREAD_ABOVE: Final = 256 * 1024
"""Payloads larger than this are compressed and parsed in a worker thread."""


def _pack(output: EvaluationOutput) -> bytes:
    return zlib.compress(output.model_dump_json().encode("utf-8"), 6)


def _unpack(data: bytes) -> EvaluationOutput:
    return EvaluationOutput.model_validate_json(zlib.decompress(data))


class OutputCache:
    """Evaluation outputs by input hash, in Redis.

    Args:
        redis: The Redis client.
        ttl_seconds: How long a result is kept; 0 keeps nothing.
    """

    def __init__(self, redis: Redis, ttl_seconds: int) -> None:
        """Keep the client and the time to live."""
        self._redis = redis
        self._ttl = ttl_seconds

    @property
    def enabled(self) -> bool:
        """Whether results are kept at all."""
        return self._ttl > 0

    async def get(self, digest: str) -> EvaluationOutput | None:
        """Return the kept output for ``digest``, or None."""
        if not self.enabled:
            return None
        try:
            data = await self._redis.get(CACHE_PREFIX + digest)
        except RedisError as exc:
            _log.info("evaluation_cache_unavailable", error_type=type(exc).__name__)
            return None
        if not isinstance(data, bytes):
            return None
        try:
            if len(data) > _THREAD_ABOVE:
                return await asyncio.to_thread(_unpack, data)
            return _unpack(data)
        except (zlib.error, ValidationError, ValueError):
            # Kept by an older engine, or damaged: compute again and replace it.
            return None

    async def put(self, digest: str, output: EvaluationOutput) -> None:
        """Keep ``output`` under ``digest``; results over :data:`MAX_CACHED_BYTES` are skipped."""
        if not self.enabled:
            return
        data = await asyncio.to_thread(_pack, output)
        if len(data) > MAX_CACHED_BYTES:
            return
        try:
            await self._redis.set(CACHE_PREFIX + digest, data, ex=self._ttl)
        except RedisError as exc:
            _log.info("evaluation_cache_unavailable", error_type=type(exc).__name__)
