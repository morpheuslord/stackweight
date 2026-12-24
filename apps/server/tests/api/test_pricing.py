import gzip

from fastapi import FastAPI
from server_support.actors import client_for, make_actor, services
from server_support.scans import queued
from sqlalchemy import select

from stackweight.providers import PRICED_PROVIDERS
from stackweight_server.db.models import AuditEvent
from stackweight_server.db.models.enums import SnapshotSource
from stackweight_server.repositories.pricing import PriceRepository


async def test_refresh_endpoint_superadmin_only(app: FastAPI) -> None:
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    user = await make_actor(app, "someone@example.com")
    async with client_for(app) as http:
        assert (await http.post("/api/v1/pricing/refresh", json={})).status_code == 401
    async with client_for(app, user) as http:
        assert (await http.post("/api/v1/pricing/refresh", json={})).status_code == 403
    async with client_for(app, admin) as http:
        response = await http.post(
            "/api/v1/pricing/refresh", json={"providers": ["aws", "aws"], "force": True}
        )
    assert response.status_code == 202, response.text
    assert len(response.json()["job_ids"]) == 1
    assert queued(app, "pricing") == [("refresh_prices", ("aws", True))]
    async with services(app).sessionmaker() as db:
        actions = (await db.execute(select(AuditEvent.action))).scalars().all()
    assert "pricing.refresh_requested" in actions


async def test_import_endpoint_stores_file_and_queues(app: FastAPI) -> None:
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    user = await make_actor(app, "someone@example.com")
    body = gzip.compress(b'{"format_version":1}\n')
    async with client_for(app, user) as http:
        assert (await http.post("/api/v1/pricing/import", content=body)).status_code == 403
    async with client_for(app, admin) as http:
        response = await http.post("/api/v1/pricing/import?force=true", content=body)
        not_gzip = await http.post("/api/v1/pricing/import", content=b"plain text")
    assert response.status_code == 202, response.text
    [(actor, (name, force))] = queued(app, "pricing")
    assert actor == "import_prices" and force is True
    assert (services(app).settings.upload_dir / str(name)).read_bytes() == body
    assert not_gzip.status_code == 415
    assert len(list(services(app).settings.upload_dir.iterdir())) == 1


async def test_import_over_limit_413(app: FastAPI) -> None:
    services(app).settings.max_price_import_bytes = 10
    admin = await make_actor(app, "root@example.com", is_superadmin=True)

    async def chunks():  # type: ignore[no-untyped-def]
        yield b"\x1f\x8b" + b"x" * 8
        yield b"y" * 8

    async with client_for(app, admin) as http:
        response = await http.post("/api/v1/pricing/import", content=chunks())
    assert response.status_code == 413
    directory = services(app).settings.upload_dir
    assert list(directory.iterdir()) == []


async def test_status_lists_each_provider(app: FastAPI) -> None:
    user = await make_actor(app, "someone@example.com")
    async with services(app).sessionmaker() as db:
        prices = PriceRepository(db)
        snapshot = await prices.add_snapshot("aws", SnapshotSource.IMPORT)
        await prices.activate(snapshot.id)
        await prices.add_snapshot("aws", SnapshotSource.FETCH)
        await db.commit()
    async with client_for(app, user) as http:
        response = await http.get("/api/v1/pricing/status")
    assert response.status_code == 200
    by_provider = {p["provider"]: p for p in response.json()}
    assert set(by_provider) == set(PRICED_PROVIDERS)
    assert by_provider["aws"]["active"]["id"] == str(snapshot.id)
    assert by_provider["aws"]["latest"]["status"] == "building"
    assert by_provider["gcp"]["active"] is None
