"""The commands of the agent against a real server, over HTTP."""

from __future__ import annotations

import asyncio
import gzip
import json
import socket
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import uvicorn
from click.testing import Result
from server_support.actors import client_for, services
from server_support.history import BUSIER, LOAD, Repo, code, run_jobs, server
from server_support.scans import agent_token, bearer
from sqlalchemy import select, update
from typer.testing import CliRunner

from stackweight.cli.app import app as cli
from stackweight_server.db.models import AgentKey, ParsedStackRecord, Project


@dataclass
class Machine:
    """One person's folder and terminal."""

    folder: Path
    env: dict[str, str]
    log: list[str] = field(default_factory=list)

    def write(self, name: str, text: str) -> None:
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run_in(self, *args: str) -> Result:
        """Run a command that takes the folder as an argument and not with -C."""
        out = CliRunner(env=self.env).invoke(cli, [*args[:2], str(self.folder), *args[2:]])
        assert out.exit_code == 0, out.output
        return out

    def run(self, *args: str, ok: bool | None = True, given: str | None = None) -> Result:
        out = CliRunner(env=self.env).invoke(cli, [*args, "-C", str(self.folder)], input=given)
        self.log.append(f"$ stackweight {' '.join(args)}\n{out.output}")
        if out.exception is not None and not isinstance(out.exception, SystemExit):
            raise out.exception
        if ok is not None:
            assert (out.exit_code == 0) is ok, "\n".join(self.log)
        return out


@dataclass
class World:
    """The server and the machines that use it."""

    repo: Repo
    url: str
    tmp: Path
    uvicorn: uvicorn.Server

    def machine(self, name: str, token: str | None = None) -> Machine:
        folder = self.tmp / name / "shop"
        folder.mkdir(parents=True)
        env = {
            "STACKWEIGHT_AGENT_KEY": token or self.repo.token,
            "STACKWEIGHT_AGENT_URL": self.url,
            "STACKWEIGHT_AGENT_CONFIG": str(self.tmp / name / "agent.toml"),
            "GIT_AUTHOR_NAME": name,
            "COLUMNS": "200",
        }
        made = Machine(folder, env)
        made.write(
            ".stackweight/project",
            f'name = "shop"\nserver = "{self.url}"\nproject_id = "{self.repo.project.id}"\n'
            "allow_http = true\n",
        )
        return made

    async def do[T](self, call: Callable[..., T], *args: object, **kwargs: object) -> T:
        """Run a command beside the server, with a worker that does the jobs."""
        running = asyncio.create_task(asyncio.to_thread(call, *args, **kwargs))
        while not running.done():
            await run_jobs(self.repo.app)
            await asyncio.sleep(0.02)
        await run_jobs(self.repo.app)
        return await running


@pytest.fixture
async def world(repo: Repo, tmp_path: Path) -> AsyncIterator[World]:
    """The test server on a port of its own, in this loop."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    config = uvicorn.Config(
        repo.app, host="127.0.0.1", port=port, lifespan="off", log_level="error"
    )
    running = uvicorn.Server(config)
    task = asyncio.create_task(running.serve())
    while not running.started:
        await asyncio.sleep(0.01)
    yield World(repo, f"http://127.0.0.1:{port}", tmp_path / "machines", running)
    running.should_exit = True
    await task


def write_four(folder: Path) -> None:
    """Write a base on AWS and three deployments beside it, on three clouds."""
    files = {
        "infra/main.tf": code(server()),
        "azure/photos/main.bicep": """\
resource store 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'shopphotos'
  location: 'centralindia'
  sku: {
    name: 'Standard_LRS'
  }
  kind: 'StorageV2'
}
""",
        "aws/reports/template.yaml": """\
AWSTemplateFormatVersion: "2010-09-09"
Resources:
  Reports:
    Type: AWS::S3::Bucket
    Properties:
      BucketName: shop-reports
""",
        "k8s/feed/feed.yaml": """\
apiVersion: apps/v1
kind: Deployment
metadata:
  name: feed
spec:
  replicas: 2
  selector:
    matchLabels: {app: feed}
  template:
    metadata:
      labels: {app: feed}
    spec:
      containers:
        - name: feed
          image: example/feed:1
          resources:
            requests: {cpu: 250m, memory: 256Mi}
""",
        ".stackweight/load": LOAD,
    }
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


async def test_scan_and_push(world: World) -> None:
    ana = world.machine("ana")
    ana.write("infra/main.tf", code(server()))
    ana.write(".stackweight/load", LOAD)
    scan = await world.do(ana.run, "scan")
    assert "Price   $7.30 a month" in scan.output
    assert "Nothing is saved yet.   Next: stackweight push" in scan.output
    assert await world.repo.get("scans") == []
    first = await world.do(ana.run, "push", "-m", "Start")
    assert "Sent as #1 on main." in first.output
    ana.write("infra/main.tf", code(server(size="t3.small")))
    second = await world.do(ana.run, "push", "-m", "Bigger")
    assert "Price   $7.30 to $15    +$7.30" in second.output
    assert "Sent as #2 on main." in second.output
    scans = await world.repo.get("scans")
    assert [s["message"] for s in scans] == ["Bigger", "Start"]
    assert scans[0]["parents"] == [scans[1]["id"]]
    shown = json.loads((await world.do(ana.run, "scan", "--json")).output)
    assert shown["changed"] is False
    assert Decimal(shown["after"]["total_usd"]) == Decimal(scans[0]["total_usd"])
    again = await world.do(ana.run, "push")
    assert "Nothing changed since #2." in again.output


async def test_two_machines(world: World) -> None:
    """One pushes, the other is told so, pulls and goes on; both changed the load and the code."""
    ana, ben = world.machine("ana"), world.machine("ben")
    ana.write("infra/main.tf", code(server()))
    ana.write(".stackweight/load", LOAD)
    await world.do(ana.run, "push", "-m", "Start")
    got = await world.do(ben.run, "pull")
    assert "main is at #1 now: Start" in got.output
    assert (ben.folder / ".stackweight/load").read_text() == LOAD
    ben.write("infra/main.tf", code(server()))
    ben.write("photos/main.tf", code(server("worker", "t3.small")))
    assert "Nothing is saved yet." in (await world.do(ben.run, "scan")).output

    ana.write("infra/main.tf", code(server(size="t3.medium")))
    await world.do(ana.run, "push", "-m", "Bigger")
    late = await world.do(ben.run, "push", "-m", "Photos", ok=False)
    assert late.exit_code == 1
    assert "main has a newer scan, #2 by ci. Nothing was saved" in late.output
    assert "stackweight pull" in late.output
    assert len(await world.repo.get("scans")) == 2

    # Offline work goes on top of what the other one sent.
    away = await world.do(ben.run, "push", "-m", "Photos", "--offline")
    assert "It goes to the server with the next push." in away.output
    pulled = await world.do(ben.run, "pull")
    assert "1 scan of yours on top of it" in pulled.output
    ben.write("infra/main.tf", code(server(size="t3.medium")))
    sent = await world.do(ben.run, "push")
    assert "Sent as #3 on main." in sent.output
    scans = await world.repo.get("scans")
    assert [s["message"] for s in scans] == ["Photos", "Bigger", "Start"]
    assert Decimal(scans[0]["total_usd"]) == Decimal("29.2") + Decimal("14.6")
    await world.do(ana.run, "pull")
    log = await world.do(ana.run, "log", "--json")
    assert [c["number"] for c in json.loads(log.output)] == [3, 2, 1]


async def test_branches_and_merges(world: World) -> None:
    ana, ben = world.machine("ana"), world.machine("ben")
    ana.write("infra/main.tf", code(server()))
    ana.write("photos/main.tf", code(server("worker")))
    ana.write(".stackweight/load", LOAD)
    await world.do(ana.run, "push", "-m", "Start")
    assert "On branch bigger, from scan #1." in (await world.do(ana.run, "branch", "bigger")).output
    ana.write("photos/main.tf", code(server("worker", "t3.medium")))
    on = await world.do(ana.run, "push", "-m", "Bigger worker")
    assert "Sent as scan #2 on bigger." in on.output
    await world.do(ana.run, "switch", "main")
    ana.write("photos/main.tf", code(server("worker")))
    ana.write("infra/main.tf", code(server(size="t3.small")))
    await world.do(ana.run, "push", "-m", "Bigger server")
    merged = await world.do(ana.run, "merge", "bigger")
    assert "main takes photos from bigger." in merged.output
    scans = await world.repo.get("scans")
    assert scans[0]["message"] == "Merge bigger"
    assert scans[0]["source"] == "merge"
    assert len(scans[0]["parents"]) == 2
    # The same to the cent as both changes together, read from the code, and known here at once.
    assert Decimal(scans[0]["total_usd"]) == Decimal("14.6") + Decimal("29.2")
    listed = json.loads((await world.do(ana.run, "log", "--json")).output)
    assert Decimal(listed[0]["total_usd"]) == Decimal(scans[0]["total_usd"])

    await world.do(ben.run, "pull")
    listed = await world.do(ben.run, "branch")
    assert "merged as #4" in listed.output
    graph = await world.do(ben.run, "log", "--graph")
    assert "Merge bigger" in graph.output
    diff = await world.do(ben.run, "diff", "1", "main")
    assert "Price   $15 to $44    +$29" in diff.output, diff.output
    blame = await world.do(ben.run, "blame", "worker")
    assert "t3.medium" in blame.output
    back = await world.do(ben.run, "undo", "1")
    assert "Back to #1, Start. It is #5 on main." in back.output
    scans = await world.repo.get("scans")
    assert scans[0]["source"] == "restore"
    assert "v1 is #1 now." in (await world.do(ben.run, "tag", "v1", "1")).output
    assert [t["name"] for t in await world.repo.get("tags")] == ["v1"]


async def test_two_loads_are_worked_out_by_the_server(world: World) -> None:
    ana = world.machine("ana")
    ana.write("infra/main.tf", code(server()))
    ana.write(".stackweight/load", LOAD)
    await world.do(ana.run, "push", "-m", "Start")
    ana.write(".stackweight/load", BUSIER)
    await world.do(ana.run, "push", "-m", "Busier")
    listed = json.loads((await world.do(ana.run, "log", "--json")).output)
    out = await world.do(ana.run, "diff", "load@1", "load@2")
    assert "~ users   100 to 400" in out.output
    assert "Price   $7.30 in both" in out.output
    found = json.loads((await world.do(ana.run, "diff", "load@1", "load@2", "--json")).output)
    sides = found["scenes"][0]
    assert [sides["after"]["holds_users"], sides["before"]["holds_users"]] == [
        row["holds_users"] for row in listed
    ]


async def test_what_is_live_is_not_for_a_key_to_say(world: World) -> None:
    ana = world.machine("ana")
    ana.write("infra/main.tf", code(server()))
    await world.do(ana.run, "push", "-m", "Start")
    refused = await world.do(ana.run, "live", "1", ok=False)
    assert refused.exit_code == 3
    assert "Sign in for it with stackweight login --allow-changes" in refused.output
    assert "No scan is marked as live." in (await world.do(ana.run, "live")).output


async def test_a_conflict_waits_for_a_choice(world: World) -> None:
    ana = world.machine("ana")
    ana.write("infra/main.tf", code(server()))
    ana.write(".stackweight/load", LOAD)
    await world.do(ana.run, "push", "-m", "Start")
    await world.do(ana.run, "branch", "big")
    ana.write("infra/main.tf", code(server(size="t3.medium")))
    ana.write(".stackweight/load", BUSIER)
    await world.do(ana.run, "push", "-m", "Medium")
    await world.do(ana.run, "switch", "main")
    ana.write("infra/main.tf", code(server(size="t3.small")))
    ana.write(".stackweight/load", LOAD)
    await world.do(ana.run, "push", "-m", "Small")
    stuck = await world.do(ana.run, "merge", "big", ok=False)
    assert "base was changed on both sides, in different ways" in stuck.output
    assert len(await world.repo.get("scans")) == 3
    assert "Merging big isn't finished" in (await world.do(ana.run, "status")).output
    done = await world.do(ana.run, "merge", "--continue", "--theirs", "base")
    assert "main takes base and the load from big." in done.output
    scans = await world.repo.get("scans")
    assert Decimal(scans[0]["total_usd"]) == Decimal("29.2")
    assert (ana.folder / ".stackweight/load").read_text() == BUSIER


async def test_a_fresh_checkout_knows_what_was_there(world: World) -> None:
    """A CI job has the project file from git and no history: it gets the newest scan itself."""
    ana, job = world.machine("ana"), world.machine("job")
    ana.write("infra/main.tf", code(server()))
    ana.write(".stackweight/load", LOAD)
    await world.do(ana.run, "push", "-m", "Start")
    job.env["CI"] = "true"
    job.write("infra/main.tf", code(server(size="t3.small")))
    job.write(".stackweight/load", LOAD)
    out = json.loads((await world.do(job.run, "push", "-m", "From CI", "--json")).output)
    assert out["since"] == "#1"
    assert out["before"]["total_usd"] != out["after"]["total_usd"]
    assert out["saved"]["number"] == 2
    assert out["saved"]["sent"] is True
    scans = await world.repo.get("scans")
    assert scans[0]["parents"] == [scans[1]["id"]]


async def test_a_build_that_only_has_the_environment(world: World) -> None:
    """The address, the key and the project's id are enough."""
    ana, job = world.machine("ana"), world.machine("job")
    ana.write("infra/main.tf", code(server()))
    ana.write(".stackweight/load", LOAD)
    await world.do(ana.run, "push", "-m", "Start")
    job.write(".stackweight/project", "allow_http = true\n")  # only because this one has no TLS
    job.env |= {"CI": "true", "STACKWEIGHT_AGENT_PROJECT": str(world.repo.project.id)}
    job.write("infra/main.tf", code(server(size="t3.small")))
    given = ("scan", "--fail-if", "cost>+10%", "--markdown", str(job.folder / "comment.md"))
    out = await world.do(job.run, *given, ok=False)
    assert out.exit_code == 5
    assert "limit passed: cost>+10%: $7.30 to $15, +100.0%" in out.output
    assert "$7.30 a month more" in (job.folder / "comment.md").read_text(encoding="utf-8")


async def test_four_deployments_in_four_frameworks_on_three_clouds(world: World) -> None:
    ana = world.machine("ana")
    write_four(ana.folder)
    scan = await world.do(ana.run, "scan")
    assert "shop, 4 deployments read together" in scan.output
    first = await world.do(ana.run, "push", "-m", "All four")
    assert "Sent as #1 on main." in first.output
    (found,) = await world.repo.get("scans")
    assert {(d["name"], d["framework"]) for d in found["deployments"]} == {
        ("base", "terraform"),
        ("photos", "bicep"),
        ("reports", "cloudformation"),
        ("feed", "kubernetes"),
    }
    main = ana.folder / "azure/photos/main.bicep"
    fine = main.read_text()
    main.write_text(fine.rstrip().removesuffix("}"))
    stuck = await world.do(ana.run, "push", "-m", "Bigger resizer", ok=False)
    assert "Nothing was saved, because one of the 4 couldn't be read." in stuck.output
    assert "  stackweight push --keep photos" in stuck.output
    assert len(await world.repo.get("scans")) == 1
    ana.write("infra/main.tf", code(server(size="t3.small")))
    kept = await world.do(ana.run, "push", "--keep", "photos")
    assert "Sent as #2 on main. photos is still from #1, and says so everywhere." in kept.output
    scans = await world.repo.get("scans")
    assert {d["name"]: d["kept_from"] for d in scans[0]["deployments"]}["photos"] == "#1"


async def _personal(world: World, who: str = "editor") -> str:
    """Sign in as somebody with a short code and return the key."""
    app = world.repo.app
    async with client_for(app) as machine:
        codes = (await machine.post("/api/v1/auth/device", json={"client_name": "laptop"})).json()
        async with client_for(app, getattr(world.repo.world, who)) as person:
            body = {"user_code": codes["user_code"], "approve": True}
            assert (await person.post("/api/v1/auth/device/decide", json=body)).status_code == 204
        asked = {"device_code": codes["device_code"]}
        answer = await machine.post("/api/v1/auth/device/token", json=asked)
    return str(answer.json()["key"])


async def test_a_history_made_alone_goes_to_a_new_project(world: World) -> None:
    """Start with no server, then connect one: every scan goes there in order."""
    ana = world.machine("ana", await _personal(world, "admin"))
    (ana.folder / ".stackweight/project").unlink()
    ana.write("infra/main.tf", code(server()))
    ana.write(".stackweight/load", LOAD)
    url = ana.env.pop("STACKWEIGHT_AGENT_URL")
    assert "Next: stackweight scan" in (await world.do(ana.run_in, "init")).output
    alone = await world.do(ana.run, "push", "-m", "One")
    assert "Saved as #1 on main." in alone.output
    ana.write("infra/main.tf", code(server(size="t3.small")))
    await world.do(ana.run, "push", "-m", "Two")
    ana.env["STACKWEIGHT_AGENT_URL"] = url
    joined = await world.do(ana.run, "remote", url, "--project", "shop-two", "--allow-http")
    assert "Send your 2 scans with stackweight push." in joined.output
    sent = await world.do(ana.run, "push")
    assert "Sent as #1 on main.\nSent as #2 on main." in sent.output
    found = json.loads((await world.do(ana.run, "remote", "--json")).output)
    async with bearer(world.repo.app, ana.env["STACKWEIGHT_AGENT_KEY"]) as http:
        scans = (await http.get(f"/api/v1/projects/{found['project_id']}/scans")).json()
    assert [s["message"] for s in scans] == ["Two", "One"]


async def test_branches_made_alone_go_to_a_new_project(world: World) -> None:
    """Every scan arrives on the branch it was made on, with the number it had."""
    ana = world.machine("ana", await _personal(world, "admin"))
    (ana.folder / ".stackweight/project").unlink()
    ana.write("infra/main.tf", code(server()))
    ana.write("photos/main.tf", code(server("worker")))
    ana.write(".stackweight/load", LOAD)
    url = ana.env.pop("STACKWEIGHT_AGENT_URL")
    await world.do(ana.run_in, "init")

    async def push(message: str, *more: str) -> None:
        await world.do(ana.run, "push", "-m", message, *more)

    await push("One")
    ana.write("infra/main.tf", code(server(size="t3.small")))
    await push("Two")
    await world.do(ana.run, "branch", "bigger")  # comes before main in the alphabet
    ana.write("photos/main.tf", code(server("worker", "t3.small")))
    await push("Three, on bigger")
    await world.do(ana.run, "branch", "adventure")  # from the branch before, and before it too
    ana.write("photos/main.tf", code(server("worker", "t3.medium")))
    await push("Four, on adventure")
    await world.do(ana.run, "switch", "main")
    await world.do(ana.run, "merge", "bigger", "-m", "Five, a merge")
    await push("Six, apart", "--new-scan", "--branch", "apart")

    ana.env["STACKWEIGHT_AGENT_URL"] = url
    await world.do(ana.run, "remote", url, "--project", "shop-two", "--allow-http")
    sent = await world.do(ana.run, "push")
    assert "Sent as #1 on main." in sent.output
    found = json.loads((await world.do(ana.run, "remote", "--json")).output)
    async with bearer(world.repo.app, ana.env["STACKWEIGHT_AGENT_KEY"]) as http:
        base = f"/api/v1/projects/{found['project_id']}"
        scans = (await http.get(f"{base}/scans")).json()
        branches = (await http.get(f"{base}/branches")).json()
    assert [(s["number"], s["message"]) for s in reversed(scans)] == [
        (1, "One"),
        (2, "Two"),
        (3, "Three, on bigger"),
        (4, "Four, on adventure"),
        (5, "Five, a merge"),
        (6, "Six, apart"),
    ]
    assert {b["name"]: b["head"]["number"] for b in branches} == {
        "main": 5,
        "bigger": 3,
        "adventure": 4,
        "apart": 6,
    }


async def test_a_deployment_kept_in_another_repository(world: World) -> None:
    """Cloned into a repository with only the feed in it, a push adds that and keeps the rest."""
    ana, ben = world.machine("ana"), world.machine("feed-repo", await _personal(world))
    ana.write("infra/main.tf", code(server()))
    ana.write("photos/main.tf", code(server("worker")))
    ana.write(".stackweight/load", LOAD)
    await world.do(ana.run, "push", "-m", "Start")
    (ben.folder / ".stackweight/project").unlink()
    ben.write("deploy/main.tf", code(server("feed", "t3.small")))
    slug = world.repo.project.slug
    got = await world.do(ben.run_in, "clone", slug, "--server", world.url, "--allow-http")
    assert f"This folder is {slug} now, on main at #1." in got.output
    assert "base and photos: the code isn't in this folder." in got.output
    scan = await world.do(ben.run, "scan")
    assert "in another folder" in scan.output
    pushed = await world.do(ben.run, "push", "-m", "Add the feed")
    assert "Sent as #2 on main." in pushed.output
    scans = await world.repo.get("scans")
    assert [d["name"] for d in scans[0]["deployments"]] == ["base", "photos", "deploy"]
    assert Decimal(scans[0]["total_usd"]) == Decimal("7.3") * 2 + Decimal("14.6")
    # And the first folder doesn't lose what the other one added.
    await world.do(ana.run, "pull")
    assert "deploy" in (await world.do(ana.run, "scan")).output


async def test_the_same_code_uploaded_first(world: World) -> None:
    """An upload has its code in a folder of its own. A clone of that code is no second system."""
    ana, ben = world.machine("ana"), world.machine("repo", await _personal(world))
    parts = "".join(code(server(name)) for name in ("api", "worker", "feed"))
    ana.write("shop-main/main.tf", parts)
    await world.do(ana.run, "push", "-m", "As it was uploaded")
    (ben.folder / ".stackweight/project").unlink()
    ben.write("main.tf", parts.replace("t3.micro", "t3.small", 1))
    slug = world.repo.project.slug
    got = await world.do(ben.run_in, "clone", slug, "--server", world.url, "--allow-http")
    assert "isn't in this folder" not in got.output
    scan = await world.do(ben.run, "scan")
    assert "1 changed" in scan.output
    assert "another folder" not in scan.output
    await world.do(ben.run, "push", "-m", "A bigger one")
    scans = await world.repo.get("scans")
    assert [d["name"] for d in scans[0]["deployments"]] == ["base"]
    assert Decimal(scans[0]["total_usd"]) == Decimal("7.3") * 2 + Decimal("14.6")


async def test_code_that_was_counted_twice(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """1.0.2 made an upload and a clone of the same code two deployments. A push makes it one."""
    ana, ben = world.machine("ana"), world.machine("repo", await _personal(world))
    parts = "".join(code(server(name)) for name in ("api", "worker", "feed"))
    ana.write("shop-main/main.tf", parts)
    await world.do(ana.run, "push", "-m", "As it was uploaded")
    (ben.folder / ".stackweight/project").unlink()
    ben.write("main.tf", parts)
    slug = world.repo.project.slug
    with monkeypatch.context() as before:
        before.setattr("stackweight.repo.reading._found_here", lambda *_: {})
        await world.do(ben.run_in, "clone", slug, "--server", world.url, "--allow-http")
        await world.do(ben.run, "push", "-m", "Twice")
    scans = await world.repo.get("scans")
    assert [d["name"] for d in scans[0]["deployments"]] == ["base", "shop"]
    assert Decimal(scans[0]["total_usd"]) == Decimal("7.3") * 6
    ben.write("main.tf", parts.replace("t3.micro", "t3.small", 1))
    pushed = await world.do(ben.run, "push", "-m", "Once")
    assert "Sent as #3 on main." in pushed.output
    scans = await world.repo.get("scans")
    assert [d["name"] for d in scans[0]["deployments"]] == ["shop"]
    assert Decimal(scans[0]["total_usd"]) == Decimal("7.3") * 2 + Decimal("14.6")


async def test_two_environments_of_the_same_code(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each is in a folder of its own, with sizes of its own. A push from one keeps the other."""
    ana, ben = world.machine("ana"), world.machine("repo", await _personal(world))
    names = ("api", "worker", "feed")
    ana.write("live/main.tf", "".join(code(server(name)) for name in names))
    await world.do(ana.run, "push", "-m", "Live")
    (ben.folder / ".stackweight/project").unlink()
    ben.write("main.tf", "".join(code(server(name, "t3.small")) for name in names))
    slug = world.repo.project.slug
    with monkeypatch.context() as before:
        before.setattr("stackweight.repo.reading._found_here", lambda *_: {})
        await world.do(ben.run_in, "clone", slug, "--server", world.url, "--allow-http")
        await world.do(ben.run, "push", "-m", "And a test one")
    ben.write("more.tf", code(server("mail", "t3.small")))
    await world.do(ben.run, "push", "-m", "One more")
    scans = await world.repo.get("scans")
    assert scans[0]["number"] == 3
    assert [d["name"] for d in scans[0]["deployments"]] == ["base", "shop"]


async def test_when_the_server_is_away(world: World) -> None:
    ana = world.machine("ana")
    ana.write("infra/main.tf", code(server()))
    await world.do(ana.run, "push", "-m", "Start")
    ana.env["STACKWEIGHT_AGENT_URL"] = "http://127.0.0.1:9"
    ana.write("infra/main.tf", code(server(size="t3.small")))
    first = await world.do(ana.run, "push", "-m", "One")
    assert "The server can't be reached" in first.output
    ana.write("infra/main.tf", code(server(size="t3.medium")))
    await world.do(ana.run, "push", "-m", "Two")
    assert "2 scans to push." in (await world.do(ana.run, "status")).output
    ana.env["STACKWEIGHT_AGENT_URL"] = world.url
    sent = await world.do(ana.run, "push")
    assert "Sent as #2 on main.\nSent as #3 on main." in sent.output
    assert [s["message"] for s in await world.repo.get("scans")] == ["Two", "One", "Start"]


async def test_a_key_that_was_revoked(world: World) -> None:
    token = await agent_token(world.repo.app, world.repo.project)
    ana = world.machine("ana", token)
    ana.write("infra/main.tf", code(server()))
    # This key may only send, so nothing can be shown but the push works.
    out = await world.do(ana.run, "push", "-m", "Start")
    assert "this key can't read results, so there is no price" in out.output
    assert "Sent as #1 on main." in out.output
    async with services(world.repo.app).sessionmaker() as db:
        await db.execute(update(AgentKey).values(revoked_at=datetime.now(UTC)))
        await db.commit()
    ana.write("infra/main.tf", code(server(size="t3.small")))
    refused = await world.do(ana.run, "push", "-m", "Bigger", ok=False)
    assert refused.exit_code == 3
    assert "stackweight login" in refused.output
    assert token not in refused.output
    assert "No file changed" not in (await world.do(ana.run, "status")).output
    assert "to push" not in (await world.do(ana.run, "status")).output


FAKE = "Fixture" + "Word7x9Q"
SECRETS = f"""
variable "login" {{
  sensitive = true
  default   = "{FAKE}1"
}}
resource "aws_lambda_function" "f" {{
  function_name = "f"
  environment {{ variables = {{ WORD = var.login, API_TOKEN = "{FAKE}2" }} }}
}}
"""


async def test_no_secret_is_kept_here_or_sent(world: World) -> None:
    """Neither the history on this machine, nor a preview, nor a push with its code has one."""
    async with services(world.repo.app).sessionmaker() as db:
        project = await db.get(Project, world.repo.project.id)
        assert project is not None
        project.settings = {**(project.settings or {}), "accept_agent_code": True}
        await db.commit()
    ana = world.machine("ana")
    ana.write("infra/main.tf", code(server()) + SECRETS)
    ana.write("photos/main.tf", 'resource "aws_s3_bucket" "p" { bucket = "shop-photos" }\n')
    sent: list[bytes] = []
    real = httpx.HTTPTransport.handle_request

    def seen(transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        body = request.read()
        packed = request.headers.get("content-type") == "application/gzip"
        sent.append(gzip.decompress(body) if packed else body)
        return real(transport, request)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(httpx.HTTPTransport, "handle_request", seen)
        scan = await world.do(ana.run, "scan")
        push = await world.do(ana.run, "push", "-m", "First", "--with-code")
    assert "infra/main.tf stays here: a password or key is written in it." in push.output
    bodies = b"\n".join(sent)
    assert b"aws_lambda_function" in bodies and b"shop-photos" in bodies
    history = [
        gzip.decompress(p.read_bytes()) if p.parent.parent.name == "objects" else p.read_bytes()
        for p in (ana.folder / ".stackweight").rglob("*")
        if p.is_file()
    ]
    assert any(b"aws_lambda_function" in h for h in history)
    for text in (bodies, *history, scan.output.encode(), push.output.encode()):
        assert FAKE.encode() not in text


async def test_a_scan_from_before_secrets_were_hidden_brings_none(world: World) -> None:
    ana = world.machine("ana")
    ana.write("infra/main.tf", code(server()))
    await world.do(ana.run, "push", "-m", "First")
    async with services(world.repo.app).sessionmaker() as db:
        record = (await db.execute(select(ParsedStackRecord))).scalar_one()
        document = json.loads(json.dumps(record.document))
        held = {
            "value": f"#!/bin/sh\necho {FAKE}",
            "source": "code",
            "reason": None,
            "origin": None,
        }
        document["resources"][0]["attributes"]["user_data"] = held
        record.document = document
        await db.commit()
    ben = world.machine("ben")
    ben.write("infra/main.tf", code(server()))
    await world.do(ben.run, "pull")
    objects = [p for p in (ben.folder / ".stackweight/history/objects").rglob("*") if p.is_file()]
    kept = b"\n".join(gzip.decompress(p.read_bytes()) for p in objects)
    assert b"(script hidden: 2 lines)" in kept
    assert FAKE.encode() not in kept
