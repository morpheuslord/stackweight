"""A project with prices, a clock's worth of receivers, and nothing that leaves the machine."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import httpx
import pytest
from dramatiq.brokers.stub import StubBroker
from fastapi import FastAPI
from server_support.actors import services
from server_support.history import Repo, make_repo, set_prices
from server_support.world import build_project_world

from stackweight_server.main import create_app
from stackweight_server.settings import Settings


class Outside:
    """Stands in for the internet: Slack, webhooks and the mail service.

    Attributes:
        requests: What arrived, in order.
        status: What the hosts answer.
        ip: What every name resolves to.
    """

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.ip = "93.184.216.34"
        self.down = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("refused")
        self.requests.append(request)
        return httpx.Response(self.status, json={"id": "m"}, headers={"Location": "https://x.y/"})

    async def resolve(self, _host: str, _port: int) -> Sequence[str]:
        return [self.ip]

    @property
    def mails(self) -> list[dict[str, object]]:
        import json

        return [json.loads(r.content) for r in self.requests if "resend" in str(r.url)]

    @property
    def posts(self) -> list[httpx.Request]:
        return [r for r in self.requests if "resend" not in str(r.url)]


@pytest.fixture
def settings_overrides() -> dict[str, object]:
    return {
        "eval_processes": False,
        "agent_submissions_per_hour": 500,
        "changes_per_hour": 500,
        "mail_provider": "resend",
        "resend_api_key": "re_test",
        "mail_from": "Stackweight <sw@mail.test>",
    }


@pytest.fixture
def outside() -> Outside:
    return Outside()


@pytest.fixture
async def app(settings: Settings, broker: StubBroker, outside: Outside) -> AsyncIterator[FastAPI]:
    transport = httpx.MockTransport(outside.handle)
    application = create_app(settings, broker=broker, http_transport=transport)
    async with application.router.lifespan_context(application):
        services(application).outbound.resolve = outside.resolve
        yield application


@pytest.fixture
async def repo(app: FastAPI, tmp_path: Path) -> Repo:
    world = await build_project_world(app)
    set_prices(app)
    return await make_repo(app, world, tmp_path)
