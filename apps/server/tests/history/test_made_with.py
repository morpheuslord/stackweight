"""Every scan is worked out with the load, prices and settings it was made with."""

import uuid
from decimal import Decimal

import dramatiq
from server_support.actors import client_for, services
from server_support.history import BUSIER, HOURLY, LOAD, Repo, code, run_jobs, server, set_prices
from server_support.scans import zip_bytes

from stackweight_server.db.models import Project, Scan

MANY = 30


def _load(users: int) -> str:
    return LOAD.replace("value: 100", f"value: {users}")


async def _needs(repo: Repo, scan_id: str) -> float | None:
    """Return the users of the load a scan was worked out with."""
    async with services(repo.app).sessionmaker() as db:
        scan = await db.get(Scan, uuid.UUID(scan_id))
        assert scan is not None
        return scan.needs_users


async def _discount(repo: Repo, percent: int) -> None:
    async with services(repo.app).sessionmaker() as db:
        project = await db.get(Project, repo.project.id)
        assert project is not None
        project.settings = {**(project.settings or {}), "discounts": {"aws": str(percent)}}
        await db.commit()


def _turn_around(repo: Repo) -> None:
    """Put the waiting jobs in the opposite order."""
    waiting = services(repo.app).jobs.broker.queues["default"]  # type: ignore[attr-defined]
    found = []
    while not waiting.empty():
        found.append(waiting.get_nowait())
        waiting.task_done()
    for message in reversed(found):
        assert dramatiq.Message.decode(message)
        waiting.put(message)


async def test_scans_that_arrive_together_each_keep_their_own_load(repo: Repo) -> None:
    pushed = [
        await repo.commit(code(server()), run=False, load_yaml=_load(100 + n), message=f"{n}")
        for n in range(MANY)
    ]
    _turn_around(repo)
    await run_jobs(repo.app)
    needs = [await _needs(repo, p["id"]) for p in pushed]
    assert needs == [100 + n for n in range(MANY)]
    # The newest was pushed with what is in use now, so nothing happened to it since.
    history = await repo.get("history")
    assert [row["kind"] for row in history["rows"] if row["kind"] != "scan"] == []


async def test_scans_keep_the_prices_and_the_discount_of_their_moment(repo: Repo) -> None:
    await _discount(repo, 0)
    first = await repo.commit(code(server()), run=False)
    await _discount(repo, 50)
    second = await repo.commit(code(server(size="t3.small")), run=False)
    set_prices(repo.app, {name: str(Decimal(usd) * 2) for name, usd in HOURLY.items()})
    third = await repo.commit(code(server(size="t3.medium")), run=False)
    _turn_around(repo)
    await run_jobs(repo.app)
    totals = [(await repo.get(f"/api/v1/scans/{s['id']}"))["total_usd"] for s in (first, second)]
    assert [Decimal(t) for t in totals] == [Decimal("7.3"), Decimal("7.3")]
    shown = await repo.get(f"/api/v1/scans/{third['id']}")
    assert Decimal(shown["total_usd"]) == Decimal("29.2")


async def test_an_upload_keeps_the_load_of_the_moment_it_arrived(repo: Repo) -> None:
    await repo.commit(code(server()), load_yaml=LOAD)
    text = code(server(size="t3.small"))
    async with client_for(repo.app, repo.world.editor) as http:
        sent = await http.post(
            repo.url("scans/upload"),
            files={"file": ("s.zip", zip_bytes({"main.tf": text}), "application/zip")},
        )
    assert sent.status_code == 202, sent.text
    await repo.commit(code(server(size="t3.medium")), run=False, load_yaml=BUSIER)
    await run_jobs(repo.app)
    assert await _needs(repo, sent.json()["id"]) == 100


async def test_a_watched_scan_catches_up_with_what_changed_while_it_waited(repo: Repo) -> None:
    pushed = await repo.commit(code(server()), run=False)
    await _discount(repo, 50)
    await run_jobs(repo.app)
    shown = await repo.get(f"/api/v1/scans/{pushed['id']}")
    assert Decimal(shown["total_usd"]) == Decimal("7.3")  # the history keeps the first
    history = await repo.get("history")
    events = [row for row in history["rows"] if row["kind"] != "scan"]
    assert [e["title"] for e in events] == ["Project settings changed"]
    assert Decimal(events[0]["delta_usd"]) == Decimal("-3.65")


async def test_a_new_discount_is_named_as_what_moved_the_price(repo: Repo) -> None:
    await repo.commit(code(server()))
    await _discount(repo, 50)
    await repo.commit(code(server()), message="Same code, half the price")
    shown = await repo.get("changes?from=1&to=2")
    assert [(s["kind"], s["title"]) for s in shown["steps"]] == [
        ("price", "Discounts, commitments or credits changed")
    ]
    assert Decimal(shown["steps"][0]["usd"]) == Decimal("-3.65")
    assert "discount_pct.aws" in shown["steps"][0]["why"]
    # Seen again after yet another discount, the old scans still have their own.
    await _discount(repo, 10)
    await repo.commit(code(server(size="t3.small")))
    status = await repo.send("GET", "changes?from=1&to=3")
    assert status.status_code in (200, 202)
    await run_jobs(repo.app)
    later = await repo.get("changes?from=1&to=3")
    assert {s["kind"] for s in later["steps"]} == {"price", "change", "follow"}
    assert sum(Decimal(s["usd"]) for s in later["steps"]) == Decimal("14.6") * Decimal(
        "0.9"
    ) - Decimal("7.3")
