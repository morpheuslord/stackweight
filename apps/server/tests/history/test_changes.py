"""Comparisons: worked out once, kept, and never for somebody who may not see them."""

from decimal import Decimal

import pytest
from server_support.actors import client_for, services
from server_support.history import HOURLY, LOAD, Repo, code, read, run_jobs, server, set_prices
from server_support.scans import queued, zip_bytes
from sqlalchemy import func, select

from stackweight_server.db.models import ChangeRecord
from stackweight_server.db.models.enums import ChangeStatus
from stackweight_server.jobs.runtime import upload_path


async def _asked(repo: Repo, path: str) -> tuple[int, dict[str, object], str | None]:
    async with client_for(repo.app, repo.world.viewer) as http:
        response = await http.get(repo.url(path))
    return response.status_code, response.json(), response.headers.get("etag")


async def test_the_newest_scan_is_compared_with_the_one_before_by_itself(repo: Repo) -> None:
    await repo.commit(code(server()))
    await repo.commit(code(server(size="t3.small")))
    rows = (await repo.get("history"))["rows"]
    assert [(r["comparison"], r["headline"]) for r in rows] == [
        ("ready", "api +$7.30"),
        ("none", "The starting point"),
    ]
    status, change, etag = await _asked(repo, "changes?from=1&to=2")
    assert status == 200
    assert change["delta_usd"] == "7.3000000000000000"
    assert queued(repo.app) == []
    async with client_for(repo.app, repo.world.viewer) as http:
        same = await http.get(repo.url("changes?from=1&to=2"), headers={"If-None-Match": str(etag)})
    assert same.status_code == 304


async def test_a_new_comparison_is_worked_out_by_the_worker(repo: Repo) -> None:
    for size in ("t3.micro", "t3.small", "t3.medium"):
        await repo.commit(code(server(size=size)))
    status, body, _ = await _asked(repo, "changes?from=1&to=3")
    assert status == 202
    assert body["progress"] == 0
    assert [name for name, _ in queued(repo.app)] == ["compute_change"]
    status, again, _ = await _asked(repo, "changes?from=1&to=3")
    assert (status, again["job"]) == (202, body["job"])
    assert len(queued(repo.app)) == 1  # asking again starts nothing
    await run_jobs(repo.app)
    status, change, _ = await _asked(repo, "changes?from=1&to=3")
    assert status == 200
    steps = change["steps"]
    assert isinstance(steps, list)
    assert sum(Decimal(s["usd"]) for s in steps) == Decimal("21.9")
    async with client_for(repo.app, repo.world.viewer) as http:
        events = await http.get(repo.url(f"changes/{body['job']}/events"))
        nothing = await http.get(repo.url(f"changes/{'0' * 64}/events"))
    assert '"done"' in events.text
    assert nothing.status_code == 404


async def test_scans_with_a_provider_without_prices_are_compared(repo: Repo) -> None:
    topic = 'resource "google_pubsub_topic" "orders" {\n  name = "orders"\n}\n'
    await repo.commit(code(server(), topic))
    await repo.commit(code(server(size="t3.small"), topic))
    rows = (await repo.get("history"))["rows"]
    assert [r["comparison"] for r in rows] == ["ready", "none"]
    status, change, _ = await _asked(repo, "changes?from=1&to=2")
    assert (status, change["delta_usd"]) == (200, "7.3000000000000000")


async def test_a_price_pull_leaves_a_stored_comparison_alone(repo: Repo) -> None:
    await repo.commit(code(server()))
    await repo.commit(code(server(size="t3.small")))
    _, before, _ = await _asked(repo, "changes?from=1&to=2")
    set_prices(repo.app, {**HOURLY, "t3.small": "0.03"})
    services(repo.app).jobs.reprice_baselines("aws", delay_ms=None)
    await run_jobs(repo.app)
    status, after, _ = await _asked(repo, "changes?from=1&to=2")
    assert (status, after) == (200, before)
    # With today's prices for both sides it is another comparison.
    status, _, _ = await _asked(repo, "changes?from=1&to=2&same_inputs=true")
    assert status == 202
    await run_jobs(repo.app)
    status, today, _ = await _asked(repo, "changes?from=1&to=2&same_inputs=true")
    assert status == 200
    assert Decimal(str(today["delta_usd"])) == Decimal("14.6")


async def test_a_scan_without_an_estimate_cannot_be_compared_yet(repo: Repo) -> None:
    await repo.commit(code(server()))
    await repo.commit(code(server(size="t3.small")), run=False)
    status, body, _ = await _asked(repo, "changes?from=1&to=2")
    assert (status, body["code"]) == (409, "not_estimated")


async def test_a_comparison_that_fails_says_so_and_is_not_tried_at_once(repo: Repo) -> None:
    for size in ("t3.micro", "t3.small", "t3.medium"):
        await repo.commit(code(server(size=size)))
    await _asked(repo, "changes?from=1&to=3")
    evaluator = services(repo.app).evaluator
    working = evaluator.explain

    def broken(*_: object, **__: object) -> object:
        raise RuntimeError("no")

    evaluator.explain = broken  # type: ignore[assignment,method-assign]
    await run_jobs(repo.app)
    evaluator.explain = working  # type: ignore[method-assign]
    status, body, _ = await _asked(repo, "changes?from=1&to=3")
    assert (status, body["code"]) == (409, "change_failed")
    assert queued(repo.app) == []


async def test_comparisons_are_limited_and_need_access(repo: Repo) -> None:
    for size in ("t3.micro", "t3.small", "t3.medium"):
        await repo.commit(code(server(size=size)))
    services(repo.app).settings.changes_per_hour = 1
    assert (await _asked(repo, "changes?from=1&to=3"))[0] == 202
    status, _, _ = await _asked(repo, "changes?from=3&to=1")
    assert status == 429
    for path in ("changes?from=1&to=2", "changes/code?from=1&to=2", "changes/diagram?from=1&to=2"):
        refused = await repo.send("GET", path, None, repo.world.member)
        assert refused.status_code == 404
        missing = await repo.send("GET", path.replace("to=2", "to=77"))
        assert missing.json()["code"] == "ref_not_found"


async def test_code_from_settings_when_no_files_were_kept(repo: Repo) -> None:
    await repo.commit(code(server()))
    await repo.commit(code(server(size="t3.small"), server("two")))
    found = await repo.get("changes/code?from=1&to=2")
    assert found["source"] == "settings"
    lines = [line for f in found["files"] for h in f["hunks"] for line in h["lines"]]
    assert '  instance_type = "t3.small"' in [x["text"] for x in lines if x["op"] == "+"]
    assert sum(Decimal(x["usd"]) for x in lines if x["usd"]) == Decimal("14.6")


async def test_code_from_files_only_for_those_who_may_see_them(repo: Repo) -> None:
    texts = code(server()), code(server(size="t3.small"))
    folder = services(repo.app).settings
    folder.upload_dir.mkdir(parents=True, exist_ok=True)
    for text in texts:
        scan = await repo.commit(read(repo.tmp, text))
        upload_path(folder, scan["id"]).write_bytes(zip_bytes({"main.tf": text}))
    found = await repo.get("changes/code?from=1&to=2", repo.world.editor)
    assert found["source"] == "files"
    (file,) = found["files"]
    assert (file["path"], file["status"], Decimal(file["usd"])) == (
        "main.tf",
        "changed",
        Decimal("7.3"),
    )
    marked = [x for h in file["hunks"] for x in h["lines"] if x["usd"]]
    assert [(x["op"], x["text"]) for x in marked] == [("+", '  instance_type = "t3.small"')]
    seen = await repo.get("changes/code?from=1&to=2", repo.world.viewer)
    assert seen["source"] == "settings"


async def test_the_diagram_shows_both_sides(repo: Repo) -> None:
    await repo.commit(code(server(), server("old")))
    await repo.commit(code(server(size="t3.small"), server("new", "t3.medium")))
    found = await repo.get("changes/diagram?from=1&to=2")
    nodes = {r["address"]: r for r in found["resources"]}
    assert nodes["aws_instance.api"]["status"] == "changed"
    assert Decimal(nodes["aws_instance.api"]["after_usd"]) == Decimal("14.6")
    assert nodes["aws_instance.new"]["status"] == "added"
    assert nodes["aws_instance.old"]["status"] == "removed"
    assert Decimal(nodes["aws_instance.old"]["before_usd"]) == Decimal("7.3")


async def test_the_diagram_shows_what_goes_between_the_parts(repo: Repo) -> None:
    """The code links nothing here; the load definition says that one calls the other."""
    calls = """\
version: 1
drivers:
  users: {kind: count, value: 100}
  calls_per_user: {kind: rate, value: 1, per: users, every: second}
actions:
  open_page:
    rate: "drivers.calls_per_user * drivers.users"
    request:
      at: aws_instance.api
      steps:
        - {do: call, to: aws_instance.web, receive: 1KB}
"""
    await repo.commit(code(server(), server("web")), load_yaml=calls)
    await repo.commit(
        code(server(), server("web")), load_yaml=calls.replace("value: 100", "value: 200")
    )
    found = await repo.get("changes/diagram?from=1&to=2")
    between = {"source": "aws_instance.api", "target": "aws_instance.web"}
    (flow,) = [f for f in found["traffic"] if between.items() <= f.items()]
    assert flow["unit"] == "requests"
    assert flow["after_per_s"] == pytest.approx(2 * flow["before_per_s"])
    links = [(e["from"], e["to"], e["kind"], e["status"]) for e in found["edges"]]
    assert ("aws_instance.api", "aws_instance.web", "data_flow", "same") in links


async def test_a_resource_with_another_name_is_one_box(repo: Repo) -> None:
    await repo.commit(code(server("old")))
    await repo.commit(code(server("new")))
    found = await repo.get("changes/diagram?from=1&to=2")
    (node,) = [r for r in found["resources"] if r["type"] == "aws_instance"]
    assert (node["address"], node["before_address"]) == ("aws_instance.new", "aws_instance.old")
    assert node["status"] == "same"


async def test_only_one_row_per_comparison(repo: Repo) -> None:
    await repo.commit(code(server()), load_yaml=LOAD)
    await repo.commit(code(server(size="t3.small")))
    await _asked(repo, "changes?from=1&to=2")
    await _asked(repo, "changes?from=main&to=1")
    await run_jobs(repo.app)
    async with services(repo.app).sessionmaker() as db:
        rows = list((await db.execute(select(ChangeRecord))).scalars())
        assert await db.scalar(select(func.count(func.distinct(ChangeRecord.key)))) == len(rows)
    assert {r.status for r in rows} == {ChangeStatus.DONE}
    assert len(rows) == 2


async def test_the_life_of_one_resource(repo: Repo) -> None:
    await repo.commit(code(server("web")))
    await repo.commit(code(server("web"), server()))
    await repo.commit(code(server("web", "t3.small"), server()))
    life = await repo.get("resources/history?address=aws_instance.web")
    assert [(v["number"], v["status"]) for v in life] == [
        (1, "added"),
        (2, "same"),
        (3, "changed"),
    ]
    assert life[2]["author"]["name"] == "ci"
    missing = await repo.send("GET", "resources/history?address=aws_instance.nope")
    assert (missing.status_code, missing.json()["code"]) == (404, "resource_not_found")
