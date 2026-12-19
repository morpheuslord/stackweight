"""Create users and signed-in HTTP clients for server tests.

Sessions are made through the session store directly, so tests do not pay for password
hashing on every actor.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from stackweight_server.auth.cookies import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE
from stackweight_server.db.models import User
from stackweight_server.repositories.users import UserRepository
from stackweight_server.state import AppServices

BASE_URL = "https://sw.test"


@dataclass
class Actor:
    """A user with a live session."""

    user: User
    token: str
    csrf: str

    @property
    def id(self) -> uuid.UUID:
        """The user's id."""
        return self.user.id


def services(app: FastAPI) -> AppServices:
    """Return the application's services."""
    found: AppServices = app.state.services
    return found


async def make_user(
    app: FastAPI,
    email: str | None = None,
    *,
    password: str | None = None,
    is_superadmin: bool = False,
) -> User:
    """Create and commit a user, hashing ``password`` when one is given."""
    svc = services(app)
    async with svc.sessionmaker() as db:
        password_hash = svc.passwords.hash(password) if password else None
        user = await UserRepository(db).add(
            email or f"{uuid.uuid4().hex[:10]}@example.com",
            password_hash=password_hash,
            is_superadmin=is_superadmin,
        )
        await db.commit()
    return user


async def sign_in(app: FastAPI, user: User) -> Actor:
    """Open a session for ``user`` without going through the login endpoint."""
    token, data = await services(app).sessions.create(user.id, "127.0.0.1", "pytest")
    return Actor(user=user, token=token, csrf=data.csrf_token)


async def make_actor(app: FastAPI, email: str | None = None, **kwargs: bool) -> Actor:
    """Create a user and open a session for them."""
    return await sign_in(app, await make_user(app, email, **kwargs))


@asynccontextmanager
async def client_for(app: FastAPI, actor: Actor | None = None) -> AsyncIterator[AsyncClient]:
    """Yield an HTTP client that carries ``actor``'s cookies and CSRF header."""
    headers = {CSRF_HEADER: actor.csrf} if actor else {}
    cookies = {SESSION_COOKIE: actor.token, CSRF_COOKIE: actor.csrf} if actor else {}
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url=BASE_URL, headers=headers, cookies=cookies
    ) as http:
        yield http
