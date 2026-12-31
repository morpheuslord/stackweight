"""Reading the running cloud in the background, and the security map it makes."""

import asyncio
import gzip
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import Response
from server_support.actors import services
from server_support.history import Repo
from server_support.scans import agent_token, bearer
from sqlalchemy import select, update

from stackweight.cli.agent_config import AgentConfig
from stackweight.cli.scanner_cmd import Scanner as RealScanner
from stackweight.cli.scanner_cmd import ScannerClient
from stackweight.graph.build import build_graph
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.security import LiveCloud, read_cloudg, security_map
from stackweight.security.model import Accepted, LiveLogs
from stackweight_server.db.models import AgentKey, CloudReading, CloudScan, Project
from stackweight_server.jobs.runtime import builtin_catalog
from stackweight_server.rbac.permissions import AgentKeyScope
from stackweight_server.services import cloud_scans

SHOP = Path(__file__).parents[4] / "packages/core/tests/fixtures/security/shop"
READING = gzip.decompress(read_cloudg(SHOP / "changed").packed())
ACCOUNT = "aws:123456789012"


class Scanner:
    """What a scanner sends, with a key of the project."""

    def __init__(self, repo: Repo, token: str) -> None:
        self.repo = repo
        self.token = token

    async def send(self, method: str, path: str, **kwargs: Any) -> Response:
        async with bearer(self.repo.app, self.token) as http:
            return await http.request(method, f"/api/v1/scanner/{path}", **kwargs)

    async def claim(
        self, *accounts: str, new: bool = False, environment: str | None = None
    ) -> dict[str, Any] | None:
        body: dict[str, Any] = {"accounts": list(accounts or (ACCOUNT,)), "new": new}
        if environment is not None:  # an older scanner says nothing
            body["environment"] = environment
        found = await self.send("POST", "claim", json=body)
        assert found.status_code in (200, 204), found.text
        return found.json() if found.status_code == 200 else None

    async def progress(self, scan: dict[str, Any], step: str = "Reading", done: int = 40) -> bool:
        body = {"step": step, "done": done}
        found = await self.send("POST", f"scans/{scan['id']}/progress", json=body)
        assert found.status_code == 200, found.text
        return bool(found.json()["go_on"])

    async def result(self, scan: dict[str, Any], raw: bytes = READING) -> Response:
        return await self.send("PUT", f"scans/{scan['id']}/result", content=gzip.compress(raw))


async def switch_on(repo: Repo, **settings: Any) -> None:
    body = {"settings": {"cloud_security": {"enabled": True, **settings}}}
    done = await repo.send(
        "PATCH", f"/api/v1/projects/{repo.project.id}", body, repo.world.maintainer
    )
    assert done.status_code == 200, done.text


@pytest.fixture
async def scanner(repo: Repo) -> Scanner:
    """The shop's code is pushed, the map is on, and a scanner has asked for work once."""
    await repo.commit(parse_stack(SHOP, ParseOptions()), run=False)
    await switch_on(repo)
    scanner = Scanner(
        repo, await agent_token(repo.app, repo.project, (AgentKeyScope.SECURITY_SCAN,))
    )
    assert await scanner.claim(new=True) is None
    return scanner


async def start(repo: Repo, environment: str = "") -> dict[str, Any]:
    asked = f"?environment={environment}" if environment else ""
    found = await repo.send("POST", f"security/scans{asked}")
    assert found.status_code == 202, found.text
    body: dict[str, Any] = found.json()
    return body


async def aged(repo: Repo, scan: dict[str, Any], **ages: timedelta) -> None:
    """Put a scan's times in the past."""
    now = datetime.now(UTC)
    async with services(repo.app).sessionmaker() as db:
        values = {name: now - age for name, age in ages.items()}
        await db.execute(update(CloudScan).where(CloudScan.id == scan["id"]).values(**values))
        await db.commit()


async def look(repo: Repo) -> int:
    return await cloud_scans.look_after(services(repo.app).sessionmaker)


# -- the way it goes ------------------------------------------------------------------------------


async def test_a_scan_from_the_button_to_the_map(repo: Repo, scanner: Scanner) -> None:
    asked = await start(repo)
    assert (asked["status"], asked["clouds"], asked["regions"]) == (
        "waiting",
        ["aws"],
        ["eu-west-1"],
    )
    taken = await scanner.claim()
    assert taken == {
        "id": asked["id"],
        "clouds": ["aws"],
        "regions": ["eu-west-1"],
        "clusters": False,
        "depth": "map",
        "sign_ins": [],
        "own": True,
    }
    assert await scanner.progress(taken, "Reading databases", 55)
    state = await repo.get("security")
    assert state["scanner_connected"]
    assert state["reading"] is None
    assert (state["scan"]["status"], state["scan"]["step"], state["scan"]["done"]) == (
        "running",
        "Reading databases",
        55,
    )
    assert (await scanner.result(taken)).status_code == 204
    state = await repo.get("security")
    assert state["scan"]["status"] == "done"
    assert state["reading"]["scan_id"] == asked["id"]
    newest = (await repo.get("scans"))[0]["id"]
    found = await repo.get(f"/api/v1/scans/{newest}/security")
    assert found["counts"]["problems"] == {"now": 4, "soon": 1, "look": 3}
    assert [s["id"] for s in await repo.get("security/scans")] == [asked["id"]]


async def test_a_result_sent_twice_is_kept_once(repo: Repo, scanner: Scanner) -> None:
    await start(repo)
    taken = await scanner.claim()
    assert taken is not None
    assert (await scanner.result(taken)).status_code == 204
    assert (await scanner.result(taken)).status_code == 204


async def test_a_reading_from_a_terminal_needs_no_scanner(repo: Repo) -> None:
    await repo.commit(parse_stack(SHOP, ParseOptions()), run=False)
    async with repo.agent() as http:
        refused = await http.put(repo.url("live-cloud"), content=gzip.compress(READING))
        assert refused.json()["code"] == "security_map_off"
        await switch_on(repo)
        kept = await http.put(repo.url("live-cloud"), content=gzip.compress(READING))
        assert kept.status_code == 200, kept.text
        assert kept.json()["scan_id"] is None
        wrong = await http.put(repo.url("live-cloud"), content=gzip.compress(b'{"format": 9}'))
        assert (wrong.status_code, wrong.json()["code"]) == (422, "not_a_reading")
    gone = await repo.send("DELETE", "live-cloud", actor=repo.world.maintainer)
    assert gone.status_code == 204
    newest = (await repo.get("scans"))[0]["id"]
    missing = await repo.send("GET", f"/api/v1/scans/{newest}/security")
    assert (missing.status_code, missing.json()["code"]) == (404, "no_reading")


async def test_a_problem_that_a_maintainer_leaves_is_not_counted(repo: Repo) -> None:
    await repo.commit(parse_stack(SHOP, ParseOptions()), run=False)
    await switch_on(repo)
    async with repo.agent() as http:
        kept = await http.put(repo.url("live-cloud"), content=gzip.compress(READING))
        assert kept.status_code == 200, kept.text
    path = f"/api/v1/scans/{(await repo.get('scans'))[0]['id']}/security"
    one = next(p for p in (await repo.get(path))["problems"] if p["action"] == "look")
    said = {k: one[k] for k in ("key", "title", "action")} | {"reason": "Known", "until": None}
    await switch_on(repo, accepted=[said])
    found = await repo.get(path)
    assert found["counts"]["problems"] == {"now": 4, "soon": 1, "look": 2}
    assert [(a["problem"]["key"], a["reason"]) for a in found["accepted"]] == [
        (one["key"], "Known")
    ]
    await switch_on(repo, accepted=[said | {"until": "2026-01-01"}])
    assert (await repo.get(path))["counts"]["problems"]["look"] == 3
    wrong = {"settings": {"cloud_security": {"enabled": True, "accepted": [said | {"reason": ""}]}}}
    refused = await repo.send(
        "PATCH", f"/api/v1/projects/{repo.project.id}", wrong, repo.world.maintainer
    )
    assert refused.status_code == 422


async def test_the_file_of_the_code_and_the_project_are_one_list(
    repo: Repo, scanner: Scanner
) -> None:
    await repo.commit(parse_stack(SHOP, ParseOptions()), run=False)
    await switch_on(repo)
    live = LiveCloud.model_validate_json(READING)
    graph = build_graph(parse_stack(SHOP, ParseOptions()), builtin_catalog())
    first, other = [p for p in security_map(graph, live).problems if p.action == "look"][:2]
    said = {"key": other.key, "title": other.title, "action": "look", "reason": "In the app"}
    await switch_on(repo, accepted=[said])
    file = Accepted(key=first.key, title=first.title, action="look", reason="In the file")
    sent = live.model_copy(update={"accepted": [file]})
    async with repo.agent() as http:
        kept = await http.put(repo.url("live-cloud"), content=sent.packed())
    assert [a["key"] for a in kept.json()["accepted"]] == [other.key]
    path = f"/api/v1/scans/{(await repo.get('scans'))[0]['id']}/security"
    both = {(first.key, True), (other.key, False)}
    rows = (await repo.get(path))["accepted"]
    assert {(a["problem"]["key"], a["with_code"]) for a in rows} == both
    await start(repo)  # a scanner has no code, so it can't send the file again
    taken = await scanner.claim()
    assert taken is not None
    await scanner.result(taken)
    rows = (await repo.get(path))["accepted"]
    assert {(a["problem"]["key"], a["with_code"]) for a in rows} == both


async def test_what_logs_said_is_deleted_after_a_month(repo: Repo) -> None:
    await repo.commit(parse_stack(SHOP, ParseOptions()), run=False)
    await switch_on(repo)
    live = LiveCloud.model_validate_json(READING)
    for age, kept in ((29, True), (31, False)):
        last = datetime.now(UTC) - timedelta(days=age)
        logs = LiveLogs(first=last, last=last, kinds=["vpc_flow"], records=1)
        async with services(repo.app).sessionmaker() as db:
            await cloud_scans.keep(db, repo.project.id, live.model_copy(update={"logs": logs}))
            await db.commit()
        await look(repo)
        async with services(repo.app).sessionmaker() as db:
            reading = await db.scalar(select(CloudReading))
        assert reading is not None
        held = LiveCloud.unpacked(reading.document)
        assert (held.logs is not None, reading.logs_until is not None) == (kept, kept)
        assert held.resources == live.resources


# -- off, and who may -----------------------------------------------------------------------------


async def test_it_is_off_until_somebody_switches_it_on(repo: Repo) -> None:
    await repo.commit(parse_stack(SHOP, ParseOptions()), run=False)
    state = await repo.get("security")
    assert state["settings"] == {
        "enabled": False,
        "depth": "map",
        "schedule": "off",
        "regions": [],
        "accepted": [],
    }
    refused = await repo.send("POST", "security/scans")
    assert (refused.status_code, refused.json()["code"]) == (409, "security_map_off")
    await switch_on(repo)
    refused = await repo.send("POST", "security/scans")
    assert (refused.status_code, refused.json()["code"]) == (409, "no_scanner")


async def test_switching_it_off_takes_a_waiting_scan_away(repo: Repo, scanner: Scanner) -> None:
    await start(repo)
    await switch_on(repo, enabled=False)
    assert await scanner.claim() is None
    assert (await repo.get("security"))["scan"]["status"] == "cancelled"


async def test_viewers_look_and_do_not_start(repo: Repo, scanner: Scanner) -> None:
    refused = await repo.send("POST", "security/scans", actor=repo.world.viewer)
    assert refused.status_code == 403
    assert (await repo.get("security/scans")) == []


async def test_a_deployment_asks_for_a_scan_with_the_key_that_pushes(
    repo: Repo, scanner: Scanner
) -> None:
    async with repo.agent() as http:
        asked = await http.post(repo.url("security/scans"))
        assert asked.status_code == 202, asked.text
        ended = await http.post(repo.url(f"security/scans/{asked.json()['id']}/cancel"))
        assert ended.json()["status"] == "cancelled"
    async with bearer(repo.app, scanner.token) as http:
        assert (await http.post(repo.url("security/scans"))).status_code == 403


async def test_a_scanners_key_does_nothing_else(repo: Repo, scanner: Scanner) -> None:
    async with bearer(repo.app, scanner.token) as http:
        for path in ("security", "scans", "security/scans"):
            assert (await http.get(repo.url(path))).status_code == 403, path
        sent = await http.put(repo.url("live-cloud"), content=gzip.compress(READING))
        assert sent.status_code == 403
    async with repo.agent() as http:  # and a key that sends scans is no scanner's
        assert (await http.post("/api/v1/scanner/claim", json={})).status_code == 403


async def test_a_scanner_sees_only_its_own_project(repo: Repo, scanner: Scanner) -> None:
    asked = await start(repo)
    async with services(repo.app).sessionmaker() as db:
        other = Project(org_id=repo.project.org_id, name="Other", slug="other", settings={})
        db.add(other)
        await db.commit()
    stranger = Scanner(repo, await agent_token(repo.app, other, (AgentKeyScope.SECURITY_SCAN,)))
    assert await stranger.claim() is None
    assert (await stranger.result(asked)).status_code == 404


# -- one at a time, cancel and errors --------------------------------------------------------


async def test_a_project_has_one_scan_at_a_time(repo: Repo, scanner: Scanner) -> None:
    both = await asyncio.gather(*(repo.send("POST", "security/scans") for _ in range(3)))
    assert sorted(r.status_code for r in both) == [202, 409, 409]
    assert {r.json()["code"] for r in both if r.status_code == 409} == {"scan_active"}


async def test_two_projects_do_not_read_one_account_together(repo: Repo, scanner: Scanner) -> None:
    async with services(repo.app).sessionmaker() as db:
        other = Project(org_id=repo.project.org_id, name="Other", slug="other", settings={})
        db.add(other)
        await db.flush()
        db.add(
            CloudScan(
                project_id=other.id,
                status="running",
                scope={"clouds": ["aws"]},
                accounts=[ACCOUNT],
                attempt=1,
            )
        )
        await db.commit()
    await start(repo)
    assert await scanner.claim(ACCOUNT) is None
    assert "same account" in (await repo.get("security"))["scan"]["step"]
    assert await scanner.claim("aws:999999999999") is not None


async def test_cancel_stops_the_scanner_and_keeps_nothing(repo: Repo, scanner: Scanner) -> None:
    asked = await start(repo)
    taken = await scanner.claim()
    assert taken is not None
    stopped = await repo.send("POST", f"security/scans/{asked['id']}/cancel")
    assert stopped.json()["status"] == "cancelled"
    assert not await scanner.progress(taken)
    late = await scanner.result(taken)
    assert (late.status_code, late.json()["code"]) == (409, "scan_not_running")
    assert (await repo.get("security"))["reading"] is None
    assert (await start(repo))["status"] == "waiting"


async def test_a_failure_says_why_and_the_map_before_stays(repo: Repo, scanner: Scanner) -> None:
    await start(repo)
    first = await scanner.claim()
    assert first is not None
    await scanner.result(first)
    await start(repo)
    second = await scanner.claim()
    assert second is not None
    said = {"error": "AWS refused the sign-in: the token has expired."}
    assert (
        await scanner.send("POST", f"scans/{second['id']}/failed", json=said)
    ).status_code == 204
    state = await repo.get("security")
    assert (state["scan"]["status"], state["scan"]["error"]) == ("failed", said["error"])
    assert state["reading"]["scan_id"] == first["id"]


async def test_code_with_no_cloud_is_an_answer_and_no_scan(repo: Repo, scanner: Scanner) -> None:
    text = 'resource "null_resource" "a" {}\n'
    (repo.tmp / "bare").mkdir()
    (repo.tmp / "bare" / "main.tf").write_text(text)
    await repo.commit(parse_stack(repo.tmp / "bare", ParseOptions()), run=False)
    refused = await repo.send("POST", "security/scans")
    assert (refused.status_code, refused.json()["code"]) == (409, "no_cloud")


# -- one map for each environment ---------------------------------------------------------------


@pytest.fixture
async def prod(repo: Repo, scanner: Scanner) -> Scanner:
    """A second scanner, with a key of its own, that is signed in to production."""
    token = await agent_token(repo.app, repo.project, (AgentKeyScope.SECURITY_SCAN,))
    second = Scanner(repo, token)
    assert await second.claim(new=True, environment="prod") is None
    return second


def shop(environment: str | None, folder: Path = SHOP) -> ParsedStack:
    """Return the shop's code, read for an environment."""
    stack = parse_stack(folder, ParseOptions())
    named = [d.model_copy(update={"environment": environment}) for d in stack.deployments]
    return stack.model_copy(update={"deployments": named})


def of_age(days: int) -> bytes:
    """Return the reading as it was made some days ago."""
    live = LiveCloud.model_validate_json(READING)
    older = live.model_copy(update={"read_at": live.read_at - timedelta(days=days)})
    return gzip.decompress(older.packed())


async def test_each_scanner_gets_the_scans_of_its_environment(
    repo: Repo, scanner: Scanner, prod: Scanner
) -> None:
    general, named = await start(repo), await start(repo, "Production")
    assert (general["environment"], named["environment"]) == ("", "prod")
    again = await repo.send("POST", "security/scans?environment=prod")
    assert (again.status_code, again.json()["code"]) == (409, "scan_active")
    taken = await prod.claim("aws:2", environment="prod")
    assert taken is not None
    assert taken["id"] == named["id"]
    assert await prod.claim("aws:2", environment="prod") is None
    other = await scanner.claim()
    assert other is not None
    assert other["id"] == general["id"]


async def test_nobody_reads_an_environment_without_its_scanner(
    repo: Repo, scanner: Scanner
) -> None:
    refused = await repo.send("POST", "security/scans?environment=staging")
    assert (refused.status_code, refused.json()["code"]) == (409, "no_scanner")
    assert "SCANNER_ENVIRONMENT=staging" in refused.json()["detail"]


async def test_a_map_is_made_from_the_reading_of_its_environment(
    repo: Repo, scanner: Scanner, prod: Scanner
) -> None:
    maps = {}
    for name in (None, "production", "staging"):
        number = (await repo.commit(shop(name), run=False, message=f"For {name}"))["number"]
        found = next(s for s in await repo.get("scans") if s["number"] == number)
        assert found["environment"] == name
        maps[name] = f"/api/v1/scans/{found['id']}/security"
    async with repo.agent() as http:
        for query, days in (("", 2), ("?environment=production", 1)):
            sent = gzip.compress(of_age(days))
            kept = await http.put(repo.url(f"live-cloud{query}"), content=sent)
            assert kept.status_code == 200, kept.text
    general = (await repo.get(maps[None]))["read_at"]
    named = (await repo.get(maps["production"]))["read_at"]
    assert general < named
    assert (await repo.get(maps["staging"]))["read_at"] == general

    state = await repo.get("security?environment=production")
    assert (state["environment"], state["reading"]["environment"]) == ("prod", "prod")
    assert state["scanner_connected"]
    state = await repo.get("security?environment=staging")
    assert (state["environment"], state["reading"]["environment"]) == ("", "")
    gone = await repo.send("DELETE", "live-cloud", actor=repo.world.maintainer)
    assert gone.status_code == 204
    assert (await repo.get("security?environment=prod"))["reading"] is None


async def test_what_a_scan_read_is_kept_for_its_environment(
    repo: Repo, scanner: Scanner, prod: Scanner
) -> None:
    await start(repo, "prod")
    taken = await prod.claim(environment="prod")
    assert taken is not None
    assert (await prod.result(taken)).status_code == 204
    assert (await repo.get("security"))["reading"] is None
    state = await repo.get("security?environment=prod")
    assert state["reading"] == {
        "read_at": state["reading"]["read_at"],
        "scan_id": taken["id"],
        "environment": "prod",
    }
    assert state["scan"]["environment"] == "prod"


async def test_the_regions_are_those_of_the_environments_code(repo: Repo, prod: Scanner) -> None:
    elsewhere = repo.tmp / "elsewhere"
    elsewhere.mkdir()
    code = (SHOP / "main.tf").read_text().replace("eu-west-1", "us-east-1")
    (elsewhere / "main.tf").write_text(code)
    await repo.commit(shop("prod", elsewhere), run=False, message="Prod")
    await repo.commit(shop("staging"), run=False, message="Staging")
    assert (await start(repo, "prod"))["regions"] == ["us-east-1"]
    assert (await start(repo))["regions"] == ["eu-west-1"]


async def test_the_schedule_reads_every_environment_that_has_a_scanner(
    repo: Repo, scanner: Scanner, prod: Scanner
) -> None:
    await switch_on(repo, schedule="daily")
    assert await look(repo) == 2
    assert await look(repo) == 0
    asked = {s["environment"]: s for s in await repo.get("security/scans")}
    assert set(asked) == {"", "prod"}
    await repo.send("POST", f"security/scans/{asked['prod']['id']}/cancel")
    await aged(repo, asked["prod"], created_at=timedelta(hours=25))
    assert await look(repo) == 1


# -- what stops on the way -------------------------------------------------------------------


async def test_a_scanner_that_goes_silent_gets_one_more_try(repo: Repo, scanner: Scanner) -> None:
    asked = await start(repo)
    assert await scanner.claim() is not None
    assert await look(repo) == 0  # it was heard of a moment ago
    await aged(repo, asked, seen_at=timedelta(minutes=6))
    assert await look(repo) == 1
    assert (await repo.get("security"))["scan"]["status"] == "waiting"
    assert await scanner.claim() is not None
    await aged(repo, asked, seen_at=timedelta(minutes=6))
    assert await look(repo) == 1
    scan = (await repo.get("security"))["scan"]
    assert (scan["status"], scan["error"]) == ("failed", cloud_scans.NOT_ANSWERING)


async def test_a_scanner_that_starts_again_takes_its_scan_up(repo: Repo, scanner: Scanner) -> None:
    asked = await start(repo)
    assert await scanner.claim() is not None
    again = await scanner.claim(new=True)
    assert again is not None
    assert again["id"] == asked["id"]
    assert (await repo.get("security"))["scan"]["attempt"] == 2


async def test_a_scan_that_takes_hours_ends(repo: Repo, scanner: Scanner) -> None:
    asked = await start(repo)
    assert await scanner.claim() is not None
    await aged(repo, asked, started_at=timedelta(hours=5))
    assert await look(repo) == 1
    assert (await repo.get("security"))["scan"]["error"] == cloud_scans.TOO_LONG


async def _last_seen(repo: Repo, ago: timedelta) -> None:
    async with services(repo.app).sessionmaker() as db:
        await db.execute(
            update(AgentKey)
            .where(AgentKey.scopes.contains([AgentKeyScope.SECURITY_SCAN.value]))
            .values(last_used_at=datetime.now(UTC) - ago)
        )
        await db.commit()


async def test_a_scan_does_not_wait_for_ever_for_a_scanner(repo: Repo, scanner: Scanner) -> None:
    asked = await start(repo)
    await _last_seen(repo, timedelta(hours=1))
    assert await look(repo) == 0
    await aged(repo, asked, created_at=timedelta(hours=1))
    assert await look(repo) == 1
    scan = (await repo.get("security"))["scan"]
    assert (scan["status"], scan["error"]) == ("failed", cloud_scans.NO_SCANNER)


async def test_the_schedule_is_off_and_starts_one_a_day_when_on(
    repo: Repo, scanner: Scanner
) -> None:
    assert await look(repo) == 0
    await switch_on(repo, schedule="daily")
    assert await look(repo) == 1
    assert await look(repo) == 0
    scan = (await repo.get("security"))["scan"]
    assert (scan["status"], scan["scheduled"]) == ("waiting", True)
    taken = await scanner.claim()
    assert taken is not None
    await scanner.result(taken)
    assert await look(repo) == 0
    await aged(repo, scan, created_at=timedelta(hours=25))
    await _last_seen(repo, timedelta(hours=1))
    assert await look(repo) == 0  # nobody is there to do it
    await _last_seen(repo, timedelta(0))
    assert await look(repo) == 1


async def test_what_is_kept_holds_no_secret(repo: Repo, scanner: Scanner) -> None:
    await start(repo)
    taken = await scanner.claim()
    assert taken is not None
    await scanner.result(taken)
    async with services(repo.app).sessionmaker() as db:
        reading = await db.scalar(select(cloud_scans.CloudReading))
        assert reading is not None
        text = gzip.decompress(reading.document).decode()
    assert json.loads(text)["format"] == 1
    assert "DB_PASSWORD" not in text


# -- the real scanner -------------------------------------------------------------------------


class Bridge(httpx.BaseTransport):
    """Lets the scanner, which waits for each answer, talk to the server of these tests."""

    def __init__(self, repo: Repo, token: str) -> None:
        self.loop = asyncio.get_running_loop()
        self.http = bearer(repo.app, token)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        async def ask() -> Response:
            return await self.http.request(
                request.method,
                request.url.raw_path.decode(),
                content=request.content,
                headers={"Content-Type": request.headers.get("Content-Type", "")},
            )

        found = asyncio.run_coroutine_threadsafe(ask(), self.loop).result(30)
        return httpx.Response(found.status_code, content=found.content)


async def test_the_scanner_and_the_server_understand_each_other(
    repo: Repo, scanner: Scanner, monkeypatch: pytest.MonkeyPatch
) -> None:
    program = repo.tmp / "cloudg"
    program.write_text(
        f"#!{sys.executable}\nimport shutil, sys\n"
        f"shutil.copytree({str(SHOP / 'changed')!r}, sys.argv[sys.argv.index('-o') + 1])\n"
    )
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{repo.tmp}{os.pathsep}{os.environ['PATH']}")
    config = AgentConfig.model_validate(
        {"url": "http://server:8000", "project_id": str(repo.project.id), "inside": True}
    )
    bridge = Bridge(repo, scanner.token)
    client = ScannerClient(config, scanner.token, transport=bridge)
    real = RealScanner([client], ["aws"], say=lambda _: None)
    assert not await asyncio.to_thread(real.turn)
    await start(repo)
    assert await asyncio.to_thread(real.turn)
    state = await repo.get("security")
    assert (state["scan"]["status"], state["scan"]["error"]) == ("done", None)
    newest = (await repo.get("scans"))[0]["id"]
    found = await repo.get(f"/api/v1/scans/{newest}/security")
    assert found["counts"]["problems"]["now"] == 4


async def test_the_scanner_gets_the_sign_in_of_the_page(repo: Repo, scanner: Scanner) -> None:
    details = {"kind": "aws_key", "access_key_id": "AKIAEXAMPLEEXAMPLE12"}
    body = {"details": details, "secret": "not-a-real-key"}
    saved = await repo.send("PUT", "cloud-sign-ins", body, repo.world.maintainer)
    assert saved.status_code == 200, saved.text
    config = AgentConfig.model_validate(
        {"url": "http://server:8000", "project_id": str(repo.project.id), "inside": True}
    )
    client = ScannerClient(config, scanner.token, transport=Bridge(repo, scanner.token))
    await start(repo)
    job = await asyncio.to_thread(client.claim, [], new=False)
    assert job is not None
    assert (job.sign_ins, job.own) == (["aws"], True)
    (given,) = await asyncio.to_thread(client.sign_in, job)
    assert given.details.model_dump(mode="json") == details
    assert given.secret.get_secret_value() == "not-a-real-key"
