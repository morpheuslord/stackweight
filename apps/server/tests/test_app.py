import re
import socket
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from server_support.actors import services

from stackweight_server.db.models import PriceSnapshot
from stackweight_server.db.models.enums import SnapshotSource, SnapshotStatus
from stackweight_server.main import create_app
from stackweight_server.settings import Settings

PROBLEM = "application/problem+json"


async def test_healthz_ok(client: AsyncClient) -> None:
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["x-request-id"]


async def test_readyz_ok(client: AsyncClient) -> None:
    response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok", "redis": "ok", "evaluation": "ok"}


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def test_readyz_fails_without_db(settings: Settings) -> None:
    broken = settings.model_copy(
        update={
            "database_url": settings.database_url.__class__(
                f"postgresql://sw:pw@127.0.0.1:{_closed_port()}/sw"
            )
        }
    )
    app = create_app(broken)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="https://sw.test") as http,
    ):
        response = await http.get("/readyz")
    assert response.status_code == 503
    assert response.headers["content-type"] == PROBLEM
    body = response.json()
    assert body["status"] == 503
    assert body["checks"] == {"database": "fail", "redis": "ok", "evaluation": "ok"}


async def test_unknown_route_is_problem_json(client: AsyncClient) -> None:
    response = await client.get("/api/v1/nothing-here")
    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM
    body = response.json()
    assert body["type"] == "about:blank"
    assert body["title"] == "Not Found"
    assert body["status"] == 404
    assert body["instance"] == "/api/v1/nothing-here"


async def test_method_not_allowed_is_problem_json(client: AsyncClient) -> None:
    response = await client.post("/healthz")
    assert response.status_code == 405
    assert response.headers["content-type"] == PROBLEM


async def test_validation_error_is_422_problem(app: object) -> None:
    from fastapi import FastAPI
    from pydantic import BaseModel, ConfigDict

    class Body(BaseModel):
        model_config = ConfigDict(extra="forbid")
        password: str
        count: int

    assert isinstance(app, FastAPI)

    @app.post("/_test/validate")
    async def validate(body: Body) -> dict[str, int]:
        return {"count": body.count}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://sw.test") as http:
        response = await http.post(
            "/_test/validate", json={"password": "hunter2-secret", "count": "x", "other": 1}
        )
    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM
    body = response.json()
    assert body["status"] == 422
    locations = {tuple(e["loc"]) for e in body["errors"]}
    assert ("body", "count") in locations
    assert ("body", "other") in locations
    assert "hunter2-secret" not in response.text


async def test_unexpected_error_is_generic_500_problem(app: object) -> None:
    from fastapi import FastAPI

    assert isinstance(app, FastAPI)

    @app.get("/_test/boom")
    async def boom() -> None:
        raise RuntimeError("internal detail that must not leak")

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="https://sw.test") as http:
        response = await http.get("/_test/boom")
    assert response.status_code == 500
    assert response.headers["content-type"] == PROBLEM
    assert "internal detail" not in response.text


async def test_request_id_is_reused_when_plain(client: AsyncClient) -> None:
    response = await client.get("/healthz", headers={"X-Request-ID": "abc-123"})
    assert response.headers["x-request-id"] == "abc-123"
    response = await client.get("/healthz", headers={"X-Request-ID": "bad id\n"})
    assert response.headers["x-request-id"] != "bad id\n"


async def test_metrics_served_inside_allowed_cidrs(client: AsyncClient) -> None:
    await client.get("/healthz")
    response = await client.get("/metrics")
    assert response.status_code == 200
    assert 'stackweight_http_requests_total{method="GET",route="/healthz",status="200"}' in (
        response.text
    )


async def test_metrics_say_how_old_the_prices_are(app: FastAPI, client: AsyncClient) -> None:
    async with services(app).sessionmaker() as db:
        now = datetime.now(UTC)
        db.add_all(
            PriceSnapshot(
                provider=provider,
                status=status,
                source=SnapshotSource.FETCH,
                started_at=now - timedelta(hours=age + 1),
                activated_at=now - timedelta(hours=age),
            )
            for provider, status, age in (
                ("aws", SnapshotStatus.ACTIVE, 2),
                ("aws", SnapshotStatus.SUPERSEDED, 30),
                ("gcp", SnapshotStatus.ACTIVE, 5),
            )
        )
        await db.commit()
    text = (await client.get("/metrics")).text
    ages = dict(
        re.findall(r'stackweight_price_snapshot_age_seconds\{provider="(\w+)"\} ([\d.e+]+)', text)
    )
    assert {k: round(float(v) / 3600) for k, v in ages.items()} == {"aws": 2, "gcp": 5}


@pytest.mark.parametrize("address", ["10.1.2.3", "not-an-ip"])
async def test_metrics_refused_outside_allowed_cidrs(app: object, address: str) -> None:
    transport = ASGITransport(app=app, client=(address, 4321))  # type: ignore[arg-type]
    async with AsyncClient(transport=transport, base_url="https://sw.test") as http:
        response = await http.get("/metrics")
    assert response.status_code == 403
    assert response.headers["content-type"] == PROBLEM


async def test_openapi_served_under_api_prefix(client: AsyncClient) -> None:
    response = await client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    assert response.json()["info"]["title"] == "Stackweight"


async def test_readyz_restarts_a_broken_evaluation_pool(app: object, client: AsyncClient) -> None:
    from concurrent.futures.process import BrokenProcessPool

    from server_support.crash import crash

    from stackweight_server.evaluation.worker import EvaluationPool

    pool = app.state.services.eval_executor  # type: ignore[attr-defined]
    assert isinstance(pool, EvaluationPool)
    with pytest.raises(BrokenProcessPool):
        pool.submit(crash).result(timeout=60)
    response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json()["evaluation"] == "restarted"
    assert pool.restarts == 1
    assert (await client.get("/readyz")).json()["evaluation"] == "ok"
