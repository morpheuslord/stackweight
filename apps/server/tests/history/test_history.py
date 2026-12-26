"""The list of versions, the events between them, the chart, and what upgrades leave to do."""

from decimal import Decimal
from typing import Any

import pytest
from server_support.actors import client_for, services
from server_support.history import BUSIER, HOURLY, LOAD, Repo, code, run_jobs, server, set_prices
from server_support.scans import queued
from sqlalchemy import event, select, update

from stackweight_server.db.models import EvaluationRecord, HistoryEvent, Scan

SIZES = ("t3.micro", "t3.small", "t3.medium")


async def _in_the_list(repo: Repo) -> dict[str, Any]:
    """Return the project's figures as the list of projects and the overview show them."""
    projects = await repo.get(f"/api/v1/orgs/{repo.project.org_id}/projects")
    found: dict[str, Any] = next(p["baseline"] for p in projects if p["id"] == str(repo.project.id))
    return found


async def _save_load(repo: Repo, text: str, message: str) -> None:
    body = {"source_yaml": text, "message": message}
    sets = await repo.get("definition-sets")
    if sets:
        response = await repo.send(
            "PUT",
            f"/api/v1/definition-sets/{sets[0]['id']}",
            {"source_yaml": text, "message": message},
        )
    else:
        response = await repo.send("POST", "definition-sets", {"name": "Load", **body})
    assert response.status_code in (200, 201), response.text
    await run_jobs(repo.app)


async def test_pages_of_the_history(repo: Repo) -> None:
    for size in SIZES:
        await repo.commit(code(server(size=size)))
    first = await repo.get("history?limit=2")
    assert [r["scan"]["number"] for r in first["rows"]] == [3, 2]
    assert [Decimal(r["delta_usd"]) for r in first["rows"]] == [Decimal("14.6"), Decimal("7.3")]
    rest = await repo.get(f"history?limit=2&cursor={first['next']}")
    assert [r["scan"]["number"] for r in rest["rows"]] == [1]
    assert rest["next"] is None
    bad = await repo.send("GET", "history?cursor=nonsense")
    assert (bad.status_code, bad.json()["code"]) == (400, "bad_cursor")


async def test_a_price_pull_that_moves_the_newest_scan_is_an_event(repo: Repo) -> None:
    await repo.commit(code(server()))
    await repo.commit(code(server(size="t3.small")))
    set_prices(repo.app, {**HOURLY, "t3.micro": "0.05", "t3.small": "0.03"})
    services(repo.app).jobs.reprice_baselines("aws", delay_ms=None)
    ran = await run_jobs(repo.app)
    assert ran == ["reprice_baselines", "evaluate_scenario"]  # the older scan is left alone
    rows = (await repo.get("history"))["rows"]
    assert [r["kind"] for r in rows] == ["prices", "scan", "scan"]
    pulled = rows[0]
    assert pulled["title"] == "AWS prices pulled"
    assert Decimal(pulled["delta_usd"]) == Decimal("7.3")
    assert pulled["by"] == "schedule"
    assert "api" in pulled["detail"]
    # Both scans keep the price of their time.
    assert [Decimal(r["scan"]["total_usd"]) for r in rows[1:]] == [Decimal("14.6"), Decimal("7.3")]
    assert [r["kind"] for r in (await repo.get("history?events=false"))["rows"]] == ["scan"] * 2


async def test_a_total_with_a_part_missing_says_so_everywhere(repo: Repo) -> None:
    """The history and the branches count what their own total leaves out."""
    await repo.commit(code(server(), server("odd", size="x9.unknown")))
    await repo.commit(code(server()))
    page = await repo.get("history")
    # The made-up prices have none for the data a server sends, so it is never whole.
    assert [r["scan"]["unpriced"] for r in page["rows"]] == [1, 2]
    await repo.send("POST", "branches", {"name": "old", "from": "1"})
    heads = {b["name"]: b["head"]["unpriced"] for b in await repo.get("branches")}
    assert heads == {"main": 1, "old": 2}
    assert [s["unpriced"] for s in await repo.get("scans")] == [1, 2]


async def test_what_the_scan_could_not_read_counts_as_missing_everywhere(repo: Repo) -> None:
    """A module in another folder, and three machines of a provider that nobody here reads."""
    await repo.commit(code(server()))
    droplets = 'resource "digitalocean_droplet" "web" {\n  count = 3\n}'
    await repo.commit(code(server(), 'module "net" {\n  source = "../../net"\n}', droplets))
    assert [s["unpriced"] for s in await repo.get("scans")] == [3, 1]
    assert [r["scan"]["unpriced"] for r in (await repo.get("history"))["rows"]] == [3, 1]
    assert (await _in_the_list(repo))["unpriced"] == 3


async def _pull(repo: Repo, **hourly: str) -> None:
    changed = {k.replace("_", "."): v for k, v in hourly.items()}
    set_prices(repo.app, {**HOURLY, **changed})
    services(repo.app).jobs.reprice_baselines("aws", delay_ms=None)
    await run_jobs(repo.app)


async def test_the_rows_of_the_history_add_up(repo: Repo) -> None:
    """A price pull has a row of its own, so the next scan doesn't count it again."""
    await repo.commit(code(server()))
    await _pull(repo, t3_micro="0.05")
    await repo.commit(code(server(), server("web")))
    page = await repo.get("history")
    assert [r["kind"] for r in page["rows"]] == ["scan", "prices", "scan"]
    assert [r["delta_usd"] and Decimal(r["delta_usd"]) for r in page["rows"]] == [
        Decimal("36.5"),
        Decimal("29.2"),
        None,
    ]
    assert "web" in page["rows"][0]["headline"]
    assert "cheaper" not in page["rows"][0]["headline"]
    # Without the rows in between, a scan is measured against the scan before it.
    (newest, _) = (await repo.get("history?events=false"))["rows"]
    assert Decimal(newest["delta_usd"]) == Decimal("65.7")


async def test_a_price_no_row_told_of_is_named_in_the_headline(repo: Repo) -> None:
    """A scan sent before the pull was worked out carries what the pull did too."""
    await repo.commit(code(server()))
    await _pull(repo, t3_micro="0.05")
    set_prices(repo.app, {**HOURLY, "t3.micro": "0.5"})
    await repo.commit(code(server(), server("web")))
    rows = (await repo.get("history"))["rows"]
    assert [r["kind"] for r in rows] == ["scan", "prices", "scan"]
    assert "web added" in rows[0]["headline"]
    assert "api +" in rows[0]["headline"]


async def test_the_life_of_a_resource_has_the_prices_that_moved_it(repo: Repo) -> None:
    await repo.commit(code(server()))
    await _pull(repo, t3_small="0.5")  # another size: nothing to say here
    await _pull(repo, t3_micro="0.05")
    await repo.commit(code(server(), server("web")))
    life = await repo.get("resources/history?address=aws_instance.api")
    assert [(v["kind"], v["number"], v["status"], v["title"]) for v in life] == [
        ("scan", 1, "added", "api added"),
        ("prices", None, "follows", "AWS prices pulled"),
        ("scan", 2, "same", "Not changed"),
    ]
    assert [Decimal(v["usd"]) for v in life] == [Decimal("7.3"), Decimal("36.5"), Decimal("36.5")]


async def test_a_resource_keeps_its_past_when_a_deployment_joins(repo: Repo) -> None:
    """With a second folder every address gets its folder in front."""
    await repo.commit(repo.folders(infra=code(server())))
    await repo.commit(repo.folders(infra=code(server()), extra=code(server("web"))))
    life = await repo.get("resources/history?address=infra:aws_instance.api")
    assert [(v["number"], v["status"], v["title"]) for v in life] == [
        (1, "added", "api added"),
        (2, "same", "Not changed"),
    ]


async def test_a_price_pull_that_moves_nothing_is_no_event(repo: Repo) -> None:
    await repo.commit(code(server()))
    set_prices(repo.app, {**HOURLY, "t3.small": "0.5"})
    services(repo.app).jobs.reprice_baselines("aws", delay_ms=None)
    await run_jobs(repo.app)
    assert [r["kind"] for r in (await repo.get("history"))["rows"]] == ["scan"]


async def test_the_live_scan_is_kept_up_to_date_too(repo: Repo) -> None:
    await repo.commit(code(server()))
    await repo.commit(code(server(size="t3.small")))
    await repo.send("PUT", "tags/live", {"scan": "1"}, repo.world.maintainer)
    await run_jobs(repo.app)
    set_prices(repo.app, {**HOURLY, "t3.micro": "0.05"})
    services(repo.app).jobs.reprice_baselines("aws", delay_ms=None)
    await run_jobs(repo.app)
    async with services(repo.app).sessionmaker() as db:
        (moved,) = (await db.execute(select(HistoryEvent))).scalars()
    assert moved.branch_id is None
    assert moved.after_usd - moved.before_usd == Decimal("29.2")


async def test_a_load_version_is_an_event_with_what_it_did(repo: Repo) -> None:
    await repo.commit(code(server()))
    await _save_load(repo, LOAD, "First load")
    await _save_load(repo, BUSIER, "Four times the users")
    rows = (await repo.get("history"))["rows"]
    assert [(r["kind"], r.get("detail")) for r in rows[:2]] == [
        ("load", "Four times the users"),
        ("load", "First load"),
    ]
    assert rows[0]["by"] == "editor"
    assert rows[0]["holds_after"] == 400


async def test_an_earlier_load_brought_back_is_the_one_in_force(repo: Repo) -> None:
    """Its evaluation is older than the one it takes over from, and stored under v1."""
    await repo.commit(code(server()))
    await _save_load(repo, LOAD, "First load")
    first = await _in_the_list(repo)
    await _save_load(repo, BUSIER, "Four times the users")
    busier = await _in_the_list(repo)
    await _save_load(repo, LOAD, "Back to the first load")
    # The list of projects has the figures of the load in force too, not of the newest text.
    back = await _in_the_list(repo)
    assert back["top_bottleneck"] == first["top_bottleneck"] != busier["top_bottleneck"]
    rows = (await repo.get("history"))["rows"]
    assert [(r["title"], r["detail"]) for r in rows[:3]] == [
        ("Load definition v3", "Back to the first load"),
        ("Load definition v2", "Four times the users"),
        ("Load definition v1", "First load"),
    ]
    assert [r["holds_after"] for r in rows[:3]] == [400, 400, 400]
    (newest, *_) = await repo.get("load/versions")
    assert (newest["version"], [s["number"] for s in newest["used_by"]]) == (3, [1])
    chart = await repo.get("history/chart?metric=load")
    assert [p["kind"] for p in chart["points"]] == ["scan", "load", "load", "load"]
    ids = [r["id"] for r in rows[:3]][::-1]
    assert [p["ref"] for p in chart["points"][1:]] == ids
    async with services(repo.app).sessionmaker() as db:
        latest = await db.scalar(
            select(EvaluationRecord).order_by(EvaluationRecord.computed_at.desc()).limit(1)
        )
    assert latest is not None
    hops = latest.load["result"]["routing"]["hops"]
    assert [h["per_s_avg"] for h in hops if h["operation"] == "api_request"] == [100]


async def test_an_upgrade_is_an_event_when_the_total_moved(repo: Repo) -> None:
    await repo.commit(code(server()))
    async with services(repo.app).sessionmaker() as db:
        await db.execute(
            update(EvaluationRecord).values(engine_id="core/0.9.0", input_hash="0" * 64)
        )
        await db.execute(update(Scan).values(total_usd=Decimal("5")))
        await db.commit()
    services(repo.app).jobs.refresh_history()
    assert await run_jobs(repo.app) == ["refresh_history", "evaluate_scenario"]
    rows = (await repo.get("history"))["rows"]
    assert [r["kind"] for r in rows] == ["update", "scan"]
    assert rows[0]["title"].startswith("Stackweight ")
    services(repo.app).jobs.refresh_history()
    assert await run_jobs(repo.app) == ["refresh_history"]


async def test_the_history_of_one_branch(repo: Repo) -> None:
    await repo.commit(code(server()))
    await repo.send("POST", "branches", {"name": "try", "from": "main"})
    await repo.commit(code(server(size="t3.small")), branch="try")
    await repo.commit(code(server(size="t3.medium")))
    page = await repo.get("history?branch=try")
    assert [r["scan"]["number"] for r in page["rows"]] == [2, 1]
    branches = {b["name"]: b for b in page["branches"]}
    assert (branches["try"]["ahead"], branches["try"]["behind"]) == (1, 1)
    assert Decimal(branches["try"]["delta_usd"]) == Decimal("-14.6")
    missing = await repo.send("GET", "history?branch=nope")
    assert missing.status_code == 404


async def test_the_chart(repo: Repo) -> None:
    await repo.commit(code(server()), load_yaml=LOAD)
    await repo.commit(code(server(size="t3.medium")))
    price = await repo.get("history/chart?metric=price")
    assert [p["value"] for p in price["points"]] == [7.3, 29.2]
    load = await repo.get("history/chart?metric=load")
    assert [p["value"] for p in load["points"]] == [400, 800]
    assert load["needs"] == 100


@pytest.mark.parametrize(
    "path", ["history", "history/chart", "branches", "tags", "load/versions", "deployments"]
)
async def test_reading_needs_access(repo: Repo, path: str) -> None:
    await repo.get(path)
    for actor in (repo.world.member, repo.world.other_admin):
        assert (await repo.send("GET", path, None, actor)).status_code == 404
    async with client_for(repo.app) as http:
        assert (await http.get(repo.url(path))).status_code == 401
    async with repo.agent() as http:
        assert (await http.get(repo.url(path))).status_code == 200


async def test_the_number_of_queries_does_not_grow_with_the_history(repo: Repo) -> None:
    engine = services(repo.app).sessionmaker.kw["bind"].sync_engine

    async def count(path: str) -> int:
        seen: list[str] = []

        def record(*args: object) -> None:
            seen.append(str(args[2]))

        event.listen(engine, "before_cursor_execute", record)
        try:
            await repo.get(path)
        finally:
            event.remove(engine, "before_cursor_execute", record)
        return len(seen)

    paths = ("history", "branches", "scans", "history/chart", "load/versions")

    async def grow(n: int) -> None:
        for i in range(n):
            await repo.send("POST", "branches", {"name": f"b{n}{i}", "from": "main"})
            text = LOAD.replace("value: 100", f"value: {n * 10 + i}")
            size = SIZES[i % 3]
            await repo.commit(code(server(size=size)), branch=f"b{n}{i}", load_yaml=text)
            await repo.commit(code(server(size=size), server(f"s{n}{i}")), load_yaml=text)

    await repo.commit(code(server()))
    await grow(1)
    before = {p: await count(p) for p in paths}
    await grow(3)
    assert {p: await count(p) for p in paths} == before
    assert queued(repo.app) == []


async def test_a_discount_is_an_event(repo: Repo) -> None:
    await repo.commit(code(server()))
    path = f"/api/v1/projects/{repo.project.id}"
    await repo.send("PATCH", path, {"settings": {"retain_uploads": True}}, repo.world.maintainer)
    assert queued(repo.app) == []  # changes no estimate
    changed = {"settings": {"discounts": {"aws": "50"}}}
    await repo.send("PATCH", path, changed, repo.world.maintainer)
    await run_jobs(repo.app)
    row = (await repo.get("history"))["rows"][0]
    assert (row["kind"], row["title"]) == ("settings", "Project settings changed")
    assert Decimal(row["delta_usd"]) == Decimal("-3.65")
    assert row["detail"] == "AWS discounts and credits -$3.65"
    assert row["by"] == "maintainer"


async def test_a_load_pushed_in_a_build_names_its_key(repo: Repo) -> None:
    await repo.commit(code(server()), load_yaml=LOAD)
    await repo.commit(code(server()), load_yaml=BUSIER)
    async with repo.agent() as http:
        assert (await http.get(repo.url("history"))).status_code == 200
    rows = (await repo.get("history"))["rows"]
    assert {r["by"] for r in rows if r["kind"] == "load"} <= {"ci"}
