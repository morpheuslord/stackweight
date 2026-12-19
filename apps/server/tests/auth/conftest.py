from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from server_support.fake_oidc import CLIENT_ID, CLIENT_SECRET, ISSUER, FakeOidcProvider

from stackweight_server.main import create_app
from stackweight_server.settings import Settings


@pytest.fixture
def oidc_provider() -> FakeOidcProvider:
    return FakeOidcProvider()


@pytest.fixture
async def oidc_app(settings: Settings, oidc_provider: FakeOidcProvider) -> AsyncIterator[FastAPI]:
    configured = Settings.model_validate(
        {
            **settings.model_dump(),
            "oidc_issuer": ISSUER,
            "oidc_client_id": CLIENT_ID,
            "oidc_client_secret": CLIENT_SECRET,
        }
    )
    application = create_app(configured, http_transport=oidc_provider.transport())
    async with application.router.lifespan_context(application):
        yield application
