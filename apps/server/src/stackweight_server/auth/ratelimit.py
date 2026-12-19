"""Fixed-window rate limits kept in Redis."""

from __future__ import annotations

from redis.asyncio import Redis

from stackweight_server.auth.tokens import hash_token

_KEY = "sw:rate:"


class RateLimiter:
    """Counts hits per key in a fixed window.

    Args:
        redis: Redis client.
    """

    def __init__(self, redis: Redis) -> None:
        """Keep the client."""
        self._redis = redis

    async def hit(self, key: str, limit: int, window_seconds: int) -> bool:
        """Record one hit; return whether it is within ``limit`` for the current window.

        The key is hashed before it reaches Redis, so emails and addresses are not stored.
        """
        name = _KEY + hash_token(key)
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(name)
            pipe.expire(name, window_seconds, nx=True)
            count, _ = await pipe.execute()
        return int(count) <= limit

    async def retry_after(self, key: str) -> int:
        """Return the seconds until the window for ``key`` resets (at least 1)."""
        ttl = await self._redis.ttl(_KEY + hash_token(key))
        return max(1, int(ttl))

    async def reset(self, key: str) -> None:
        """Forget the hits recorded for ``key``."""
        await self._redis.delete(_KEY + hash_token(key))
