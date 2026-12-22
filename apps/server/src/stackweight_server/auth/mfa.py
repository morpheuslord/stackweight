"""Short-lived tokens that carry a half-finished sign-in to the second-factor step."""

from __future__ import annotations

import uuid

from redis.asyncio import Redis

from stackweight_server.auth.tokens import hash_token, new_token

_KEY = "sw:mfa:"
#: Wrong codes allowed per challenge before it is dropped.
MAX_ATTEMPTS = 5
MFA_COOKIE = "sw_mfa"


class MfaChallenges:
    """Issues and redeems second-factor challenges.

    Args:
        redis: Redis client.
        ttl_seconds: How long a challenge stays valid.
    """

    def __init__(self, redis: Redis, ttl_seconds: int) -> None:
        """Keep the client and the lifetime."""
        self._redis = redis
        self._ttl = ttl_seconds

    @property
    def ttl_seconds(self) -> int:
        """How long a challenge stays valid."""
        return self._ttl

    async def issue(self, user_id: uuid.UUID, *, remember: bool = False) -> str:
        """Start a challenge for a user whose password (or SSO sign-in) succeeded.

        ``remember`` carries "Keep me signed in" to the session the second step starts.
        """
        token = new_token()
        key = _KEY + hash_token(token)
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.hset(
                key,
                mapping={"user_id": str(user_id), "attempts": 0, "remember": int(remember)},
            )
            pipe.expire(key, self._ttl)
            await pipe.execute()
        return token

    async def user_for(self, token: str) -> uuid.UUID | None:
        """Return the user of a live challenge and count one attempt against it.

        A challenge past its attempt limit is deleted.
        """
        if not token or len(token) > 128:
            return None
        key = _KEY + hash_token(token)
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.hincrby(key, "attempts", 1)
            pipe.hget(key, "user_id")
            attempts, raw = await pipe.execute()
        if raw is None:
            await self._redis.delete(key)
            return None
        if int(attempts) > MAX_ATTEMPTS:
            await self._redis.delete(key)
            return None
        return uuid.UUID(raw.decode() if isinstance(raw, bytes) else str(raw))

    async def remembers(self, token: str) -> bool:
        """Whether the sign-in behind a live challenge asked to be remembered."""
        if not token or len(token) > 128:
            return False
        raw = await self._redis.hget(_KEY + hash_token(token), "remember")
        return raw is not None and int(raw) == 1

    async def finish(self, token: str) -> None:
        """Drop a challenge once the second factor was accepted."""
        await self._redis.delete(_KEY + hash_token(token))
