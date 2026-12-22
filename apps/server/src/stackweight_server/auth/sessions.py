"""Server-side sessions in Redis. Only a SHA-256 of each session token is stored."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, ConfigDict, ValidationError
from redis.asyncio import Redis

from stackweight_server.auth.tokens import hash_token, new_token
from stackweight_server.settings import Settings

__all__ = ["SessionData", "SessionStore", "hash_token"]

_SESSION_KEY = "sw:session:"
_USER_INDEX_KEY = "sw:user-sessions:"


class SessionData(BaseModel):
    """What the server keeps about one session.

    Attributes:
        user_id: The signed-in user.
        created_at: When the session started; the absolute lifetime counts from here.
        last_seen_at: The last request; the idle timeout counts from here.
        ip: Client address at sign-in.
        user_agent: Client user agent at sign-in, cut to 512 characters.
        csrf_token: The CSRF token bound to this session (not a credential on its own).
        mfa_enrolment_required: The user must enrol a second factor before doing anything else.
        remember: "Keep me signed in" was ticked: the session lasts ``SESSION_REMEMBER_DAYS``
            with a persistent cookie instead of ending with the browser.
    """

    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime
    ip: str
    user_agent: str
    csrf_token: str
    mfa_enrolment_required: bool = False
    remember: bool = False


class SessionStore:
    """Creates, reads and revokes sessions.

    A session ends after ``SESSION_IDLE_HOURS`` without a request or ``SESSION_ABSOLUTE_DAYS``
    after sign-in. A remembered session ("Keep me signed in") ends only
    ``SESSION_REMEMBER_DAYS`` after sign-in (or ``SESSION_ABSOLUTE_DAYS``, if longer), so it
    survives nights and closed browsers.

    Args:
        redis: Redis client.
        settings: Supplies the idle timeout and the lifetimes.
    """

    def __init__(self, redis: Redis, settings: Settings) -> None:
        """Keep the client and the lifetimes."""
        self._redis = redis
        self._idle = timedelta(hours=settings.session_idle_hours)
        self._absolute = timedelta(days=settings.session_absolute_days)
        self._remembered = max(timedelta(days=settings.session_remember_days), self._absolute)

    @property
    def absolute_lifetime(self) -> timedelta:
        """How long a session that is not remembered can last at most."""
        return self._absolute

    @property
    def remembered_lifetime(self) -> timedelta:
        """How long a remembered session lasts."""
        return self._remembered

    def cookie_lifetime(self, data: SessionData) -> timedelta | None:
        """The cookie's Max-Age: the session's lifetime when remembered, else ``None``.

        ``None`` makes a browser-session cookie, which the browser drops when it closes.
        """
        return self._remembered if data.remember else None

    def _limits(self, data: SessionData) -> tuple[timedelta, timedelta]:
        """Return the absolute lifetime and the idle timeout that apply to ``data``."""
        if data.remember:
            return self._remembered, self._remembered
        return self._absolute, self._idle

    async def create(
        self,
        user_id: uuid.UUID,
        ip: str,
        user_agent: str,
        *,
        mfa_enrolment_required: bool = False,
        remember: bool = False,
    ) -> tuple[str, SessionData]:
        """Start a session.

        Returns:
            The plaintext token for the cookie, and the stored data.
        """
        now = datetime.now(UTC)
        token = new_token()
        data = SessionData(
            user_id=user_id,
            created_at=now,
            last_seen_at=now,
            ip=ip[:64],
            user_agent=user_agent[:512],
            csrf_token=new_token(),
            mfa_enrolment_required=mfa_enrolment_required,
            remember=remember,
        )
        digest = hash_token(token)
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.set(_SESSION_KEY + digest, data.model_dump_json(), ex=self._ttl(data, now))
            pipe.sadd(_USER_INDEX_KEY + str(user_id), digest)
            pipe.expire(_USER_INDEX_KEY + str(user_id), int(self._remembered.total_seconds()))
            await pipe.execute()
        return token, data

    async def get(self, token: str) -> SessionData | None:
        """Return the session for ``token`` and refresh its idle timer.

        Returns ``None`` when the token is unknown or the session passed its idle timeout or
        absolute lifetime; an expired session is deleted.
        """
        if not token or len(token) > 128:
            return None
        key = _SESSION_KEY + hash_token(token)
        raw = await self._redis.get(key)
        if raw is None:
            return None
        try:
            data = SessionData.model_validate_json(raw)
        except ValidationError:
            await self._redis.delete(key)
            return None
        now = datetime.now(UTC)
        absolute, idle = self._limits(data)
        if now - data.created_at >= absolute or now - data.last_seen_at >= idle:
            await self._delete(key, data.user_id)
            return None
        data.last_seen_at = now
        await self._redis.set(key, data.model_dump_json(), ex=self._ttl(data, now))
        return data

    async def revoke(self, token: str) -> None:
        """End one session."""
        key = _SESSION_KEY + hash_token(token)
        raw = await self._redis.get(key)
        if raw is None:
            return
        try:
            user_id = SessionData.model_validate_json(raw).user_id
        except ValidationError:
            await self._redis.delete(key)
            return
        await self._delete(key, user_id)

    async def revoke_all(self, user_id: uuid.UUID) -> None:
        """End every session of a user."""
        index = _USER_INDEX_KEY + str(user_id)
        digests = await self._redis.smembers(index)
        keys = [_SESSION_KEY + (d.decode() if isinstance(d, bytes) else str(d)) for d in digests]
        await self._redis.delete(index, *keys)

    async def _delete(self, key: str, user_id: uuid.UUID) -> None:
        digest = key.removeprefix(_SESSION_KEY)
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.delete(key)
            pipe.srem(_USER_INDEX_KEY + str(user_id), digest)
            await pipe.execute()

    def _ttl(self, data: SessionData, now: datetime) -> int:
        absolute, idle = self._limits(data)
        remaining = min(data.created_at + absolute, now + idle) - now
        return max(1, math.ceil(remaining.total_seconds()))
