"""What raises an alert, that each cause raises one, and what ends it."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.history import BUSIER, LOAD, Repo, code, run_jobs, server, set_prices
from sqlalchemy import select, update

from stackweight_server.alerts.watch import look_at, look_at_all, look_quietly
from stackweight_server.db.models import Alert, AlertDelivery, PriceSnapshot, Scan
from stackweight_server.db.models.enums import ScanStatus
from stackweight_server.jobs.reprice_job import run_reprice
from stackweight_server.jobs.runtime import JobRuntime
from stackweight_server.services.ingest import fail_scan

SMALL, MEDIUM, LARGE = (code(server(size=f"t3.{s}")) for s in ("micro", "small", "medium"))
"""7.30, 14.60 and 29.20 dollars a month."""


async def rule(repo: Repo, kind: str, amount: str | None = None, **more: Any) -> dict[str, Any]:
    body = {"kind": kind, "amount": amount, **more}
    response = await repo.send("POST", "alerts/rules", body, repo.world.maintainer)
    assert response.status_code == 201, response.text
    out: dict[str, Any] = response.json()
    return out


async def raised(repo: Repo) -> list[dict[str, Any]]:
    """Return the alerts there were, the oldest first."""
    found = await repo.get("alerts/history", repo.world.maintainer)
    return list(reversed(found["alerts"]))


async def test_a_rise_is_told_once_with_its_reason(repo: Repo) -> None:
    await repo.commit(SMALL)
    await rule(repo, "cost_rise", "5")
    assert await raised(repo) == []
    await repo.commit(MEDIUM, message="Bigger server")
    (alert,) = await raised(repo)
    assert alert["title"] == "The price went up by $7.30 a month, 100%"
    assert alert["detail"].startswith("$7.30 to $15 a month. Scan 2, Bigger server. ")
    assert "t3" in alert["detail"] or "api" in alert["detail"]
    assert (alert["scan_number"], alert["closed_at"]) == (2, None)
    # The same system again, and any number of looks, say nothing new.
    await repo.commit(code(server(size="t3.small"), "# no change"), message="Comment")
    for _ in range(3):
        await look_at(services(repo.app).sessionmaker, repo.project.id)
    assert len(await raised(repo)) == 1
    # Another rise is another cause.
    await repo.commit(LARGE)
    first, second = await raised(repo)
    assert first["ending"] == "Another change followed."
    assert second["title"].startswith("The price went up by $15 a month")
    # It is over when the price is back near where it was.
    await repo.commit(MEDIUM)
    last = (await raised(repo))[-1]
    assert last["ending"] == "The price is $15 a month now. It was $15 before the rise."


async def test_the_same_alert_twice_is_refused(repo: Repo) -> None:
    """It would send every message twice."""
    await repo.commit(SMALL)
    maintainer = repo.world.maintainer
    await rule(repo, "budget", "100")
    other = await rule(repo, "budget", "200")
    await rule(repo, "scan_failed")
    for body in ({"kind": "budget", "amount": "100.0"}, {"kind": "scan_failed"}):
        again = await repo.send("POST", "alerts/rules", body, maintainer)
        assert (again.status_code, again.json()["code"]) == (409, "alert_exists")
    async with client_for(repo.app, maintainer) as http:
        url = f"/api/v1/alert-rules/{other['id']}"
        taken = await http.patch(url, json={"amount": "100"})
        assert (taken.status_code, taken.json()["code"]) == (409, "alert_exists")
        assert (await http.patch(url, json={"amount": "200"})).status_code == 200


async def test_a_rise_in_percent_leaves_small_ones_alone(repo: Repo) -> None:
    await repo.commit(MEDIUM)
    await rule(repo, "cost_rise", "150", percent=True)
    await repo.commit(LARGE)
    assert await raised(repo) == []
    await repo.commit(SMALL)
    await repo.commit(LARGE)
    assert [a["title"] for a in await raised(repo)] == ["The price went up by $22 a month, 300%"]


async def test_a_budget_stays_one_alert_until_it_is_kept(repo: Repo) -> None:
    await repo.commit(MEDIUM)
    made = await rule(repo, "budget", "10")  # passed already, so it is said at once
    assert made["open_title"] == "Over the budget: $15 a month, and $10 is planned"
    await repo.commit(LARGE)
    (alert,) = await raised(repo)
    assert alert["closed_at"] is None
    await repo.commit(SMALL)
    (alert,) = await raised(repo)
    assert alert["ending"] == "The price is $7.30 a month now, within the budget of $10."
    await repo.commit(LARGE)
    assert len(await raised(repo)) == 2


async def test_amounts_that_round_to_the_same_are_told_apart(repo: Repo) -> None:
    await repo.commit(MEDIUM)
    made = await rule(repo, "budget", "14.55")
    assert made["open_title"] == "Over the budget: $14.60 a month, and $14.55 is planned"


async def test_a_price_pull_raises_one_too(app: FastAPI, repo: Repo) -> None:
    await repo.commit(SMALL)
    await rule(repo, "cost_rise", "20", percent=True)
    set_prices(app, {"t3.micro": "0.02", "t3.small": "0.02", "t3.medium": "0.04"})
    await run_reprice(JobRuntime.from_services(services(app)), "aws")
    await run_jobs(app)
    (alert,) = await raised(repo)
    assert alert["title"] == "The price went up by $7.30 a month, 100%"
    assert "AWS prices pulled" in alert["detail"]


async def test_too_few_users_and_a_change_of_the_load(repo: Repo) -> None:
    await repo.commit(SMALL, load_yaml=LOAD)
    now = (await repo.get("history"))["rows"][0]["scan"]
    assert now["holds_users"] is not None
    await rule(repo, "users")  # as many as the load asks for: 100
    assert await raised(repo) == []
    assert now["holds_users"] < 1000
    more = LOAD.replace("value: 100", "value: 1000")
    await repo.commit(SMALL, load_yaml=more)
    (alert,) = await raised(repo)
    assert alert["title"].endswith("users, but 1,000 are needed")
    assert "is full first: CPU" in alert["detail"]
    await repo.commit(SMALL, load_yaml=BUSIER.replace("value: 400", "value: 50"))
    (alert,) = await raised(repo)
    assert alert["ending"].endswith("users now, and 50 are needed.")


async def test_another_part_breaks_first(repo: Repo) -> None:
    two = LOAD.replace(
        '  - op: cpu_ms\n    to: "aws_instance.api"\n',
        '  - op: cpu_ms\n    to: "aws_instance.db"\n',
    )
    parts = code(server("api"), server("db", "t3.medium"))
    await repo.commit(parts, load_yaml=LOAD)
    await rule(repo, "first_limit")
    await repo.commit(parts, load_yaml=two)
    (alert,) = await raised(repo)
    assert alert["title"].startswith("Another part breaks first: db, ")
    assert alert["detail"].startswith("It was api, ")
    await repo.commit(parts, load_yaml=LOAD, message="Back")
    (alert,) = await raised(repo)
    assert alert["ending"].startswith("api, ")
    assert alert["ending"].endswith("breaks first again, as before.")


async def test_a_failed_scan_and_the_one_that_works(app: FastAPI, repo: Repo) -> None:
    await repo.commit(SMALL)
    await rule(repo, "scan_failed")
    rt = JobRuntime.from_services(services(app))
    for size in (MEDIUM, LARGE):
        body = await repo.commit(size, run=False)
        await fail_scan(rt, body["id"], "The estimate could not be computed.")
    (alert,) = await raised(repo)  # two in a row are one trouble
    assert (alert["title"], alert["detail"]) == (
        "Scan 2 failed",
        "The estimate could not be computed.",
    )
    await repo.commit(code(server("web")))
    (alert,) = await raised(repo)
    assert alert["ending"] == "Scan 4 was read."


async def test_old_prices(app: FastAPI, repo: Repo) -> None:
    await repo.commit(SMALL)
    await rule(repo, "old_prices", "7")
    async with services(app).sessionmaker() as db:
        old = datetime.now(UTC) - timedelta(days=9)
        await db.execute(update(PriceSnapshot).values(started_at=old))
        await db.commit()
    services(app).jobs.check_alerts()
    assert await run_jobs(app) == ["check_alerts"]
    (alert,) = await raised(repo)
    assert alert["title"] == "The AWS prices are 9 days old"
    set_prices(app)
    await run_reprice(JobRuntime.from_services(services(app)), "aws")
    await run_jobs(app)
    assert (await raised(repo))[0]["ending"] == "The prices are up to date again."


async def test_prices_that_a_new_pull_had_to_keep_are_old(app: FastAPI, repo: Repo) -> None:
    await repo.commit(SMALL)
    await rule(repo, "old_prices", "7")
    old = (datetime.now(UTC) - timedelta(days=9)).isoformat()
    states = {
        "AmazonEC2": {"state": "read", "read_at": datetime.now(UTC).isoformat()},
        "AmazonRDS": {"state": "kept", "read_at": old, "why": "HTTP 503"},
        "AmazonGone": {"state": "missing", "read_at": None, "why": "not listed"},
    }
    async with services(app).sessionmaker() as db:
        await db.execute(update(PriceSnapshot).values(meta={"service_states": states}))
        await db.commit()
    services(app).jobs.check_alerts()
    assert await run_jobs(app) == ["check_alerts"]
    (alert,) = await raised(repo)
    assert alert["title"] == "The AWS prices of AmazonRDS are 9 days old"


async def test_other_branches_and_unknown_prices_say_nothing(app: FastAPI, repo: Repo) -> None:
    await repo.commit(SMALL)
    await rule(repo, "budget", "10")
    await rule(repo, "cost_rise", "1")
    made = await repo.send("POST", "branches", {"name": "try", "from": "main"})
    assert made.status_code == 201
    await repo.commit(LARGE, branch="try")
    # A server nobody has a price for: the total is not known, which is not $0.
    await repo.commit(code(server(size="x9.huge")))
    assert await raised(repo) == []
    await repo.commit(LARGE)
    titles = {a["title"] for a in await raised(repo)}
    assert "The price went up by $22 a month, 300%" in titles


async def test_two_workers_at_once_raise_one(app: FastAPI, repo: Repo) -> None:
    await repo.commit(MEDIUM)
    made = await rule(repo, "budget", "10", percent=False)
    channel = {"kind": "slack", "name": "Ops", "url": "https://hooks.example.com/x"}
    await repo.send("POST", "alerts/channels", channel, repo.world.maintainer)
    async with services(app).sessionmaker() as db:
        await db.execute(Alert.__table__.delete())  # type: ignore[attr-defined]
        await db.commit()
    sessions = services(app).sessionmaker
    counts = await asyncio.gather(*(look_at(sessions, repo.project.id) for _ in range(8)))
    assert sorted(counts) == [0] * 7 + [1]
    async with sessions() as db:
        assert len((await db.execute(select(AlertDelivery))).all()) == 1
    assert made["kind"] == "budget"


async def test_a_look_that_fails_never_fails_the_job(
    app: FastAPI, repo: Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    await repo.commit(SMALL)
    await rule(repo, "budget", "1")

    async def broken(*_args: object) -> None:
        raise RuntimeError("no")

    monkeypatch.setattr("stackweight_server.alerts.watch._state", broken)
    await look_quietly(services(app).sessionmaker, repo.project.id)
    body = await repo.commit(MEDIUM)
    async with services(app).sessionmaker() as db:
        scan = await db.get(Scan, body["id"])
        assert scan is not None
        assert scan.status is ScanStatus.DONE


async def test_a_changed_or_removed_rule_ends_its_alert_without_a_word(repo: Repo) -> None:
    await repo.commit(MEDIUM)
    made = await rule(repo, "budget", "10")
    path = f"/api/v1/alert-rules/{made['id']}"
    changed = await repo.send("PATCH", path, {"amount": "12"}, repo.world.maintainer)
    assert changed.json()["open_title"] == "Over the budget: $15 a month, and $12 is planned"
    off = await repo.send("PATCH", path, {"enabled": False}, repo.world.maintainer)
    assert off.json()["open_title"] is None
    gone = await repo.send("DELETE", path, None, repo.world.maintainer)
    assert gone.status_code == 204
    assert [a["ending"] for a in await raised(repo)] == ["The alert was changed."] * 2
    assert await look_at_all(services(repo.app).sessionmaker) == 0


async def test_the_history_comes_in_pages(repo: Repo) -> None:
    await repo.commit(SMALL)
    await rule(repo, "cost_rise", "1")
    for size in (MEDIUM, LARGE) * 2:
        await repo.commit(size)
        await repo.commit(SMALL)
    async with client_for(repo.app, repo.world.viewer) as http:
        first = (await http.get(repo.url("alerts/history?limit=3"))).json()
        rest = (await http.get(repo.url(f"alerts/history?limit=3&before={first['next']}"))).json()
    assert (len(first["alerts"]), len(rest["alerts"]), rest["next"]) == (3, 1, None)
    assert first["alerts"][0]["deliveries"] is None  # who hears of it is not for a viewer
