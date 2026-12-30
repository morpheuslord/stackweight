"""Measure a running Stackweight with many projects, scans and people at the same time.

Usage:
    STACKWEIGHT_PASSWORD=... uv run python tools/measure_people.py https://localhost \
        --email you@example.com --org my-org --project shop --people 10 25 50 [--fill ...]

It signs in once and lets a number of people use the app at the same time for ``--seconds``: the
list of projects, a project, a scan with its diagram and estimate, a changed scenario (a load that
nobody asked for before, so that the engine works), the history and a comparison of two scans. Each
person opens a page, reads for a few seconds and goes on. A page takes until the last of its answers
is there, and the answers a page needs are asked for together, as a browser does. ``--upload``
sends a zip every ``--upload-every`` seconds next to that and times each until its price is there.

``--fill PROJECTS SCANS --database URL`` first copies the newest scan of ``--project`` into so many
new projects, with so many scans each. Use it only on a test server: nothing removes them again.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random
import statistics
import sys
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import psycopg
from psycopg import sql

READING = (2.0, 8.0)
"""Seconds that a person looks at a page, from and to."""
NEW = "md5(%(seed)s || {what} || p::text || '/' || n::text)::uuid"
"""The id of a copy: the same call with the same seed makes the same ids."""


@dataclass
class Place:
    """One project to open, with two of its scans."""

    id: str
    slug: str
    scan: str
    numbers: tuple[int, int]


@dataclass
class Seen:
    """What was measured in one round."""

    pages: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    requests: int = 0
    failed: list[str] = field(default_factory=list)


# -- filling the database ----------------------------------------------------------------------


def _copy(
    db: psycopg.Connection[Any],
    table: str,
    changed: dict[str, str],
    rest: str,
    given: dict[str, Any],
) -> int:
    """Copy rows of ``table``, with other values in the columns of ``changed``."""
    rows = db.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = %s "
        "AND table_schema = 'public' AND is_generated = 'NEVER' ORDER BY ordinal_position",
        [table],
    ).fetchall()
    names = [r[0] for r in rows]
    values = [sql.SQL(changed[n]) if n in changed else sql.Identifier("t", n) for n in names]
    query = sql.SQL("INSERT INTO {} ({}) SELECT {} FROM {} AS t {}").format(
        sql.Identifier(table),
        sql.SQL(", ").join(map(sql.Identifier, names)),
        sql.SQL(", ").join(values),
        sql.Identifier(table),
        sql.SQL(rest),
    )
    return db.execute(query, given).rowcount


def fill(database: str, slug: str, projects: int, scans: int) -> None:
    """Copy the newest finished scan of a project into new projects with many scans each."""
    every = "generate_series(1, %(projects)s) AS p"
    each = f"{every} CROSS JOIN generate_series(1, %(scans)s) AS n"

    def new(what: str, n: str = "n") -> str:
        return NEW.format(what=f"'{what}'").replace("n::text", f"({n})::text")

    project, branch = new("project", "0"), new("branch", "0")
    with psycopg.connect(database) as db:
        found = db.execute(
            "SELECT s.id, s.project_id, s.branch_id, c.id, e.id FROM scans s "
            "JOIN projects p ON p.id = s.project_id JOIN scenarios c ON c.scan_id = s.id "
            "JOIN evaluations e ON e.scenario_id = c.id WHERE p.slug = %s AND c.is_baseline "
            "AND s.status = 'done' ORDER BY s.number DESC, e.computed_at DESC LIMIT 1",
            [slug],
        ).fetchone()
        if found is None:
            raise SystemExit(f"{slug} has no scan with a price")
        given = dict(zip(("scan", "project", "branch", "scenario", "run"), found, strict=True))
        given |= {"projects": projects, "scans": scans, "seed": str(time.time_ns())}
        given["name"] = f"{slug}-{given['seed'][-6:]}-"
        name = "%(name)s || p"
        same = {"id": project, "slug": name, "name": name, "scan_count": "%(scans)s"}
        _copy(db, "projects", same, f", {every} WHERE t.id = %(project)s", given)
        sets = db.execute(
            "SELECT id FROM definition_sets WHERE project_id = %(project)s", given
        ).fetchall()
        given["sets"] = [s[0] for s in sets]
        own = {"id": new("set", "0"), "project_id": project}
        _copy(db, "definition_sets", own, f", {every} WHERE t.project_id = %(project)s", given)
        own = {"id": new("version", "t.version"), "set_id": new("set", "0"), "branch_id": "NULL"}
        _copy(
            db,
            "definition_set_versions",
            own,
            f", {every} WHERE t.set_id = ANY(%(sets)s)",
            given,
        )
        own = {"id": branch, "project_id": project, "head_scan_id": "NULL"}
        own |= {"from_scan_id": "NULL", "merged_scan_id": "NULL"}
        _copy(db, "branches", own, f", {every} WHERE t.id = %(branch)s", given)
        own = {
            "id": new("scan"),
            "project_id": project,
            "branch_id": branch,
            "number": "n",
            "created_at": "now() - interval '6 hours' * (%(scans)s - n)",
            "content_id": "md5(p::text || '/' || n::text)",
            "parent_scan_id": "NULL",
            "recorded_evaluation_id": "NULL",
            "total_usd": "t.total_usd * (1 + 0.1 * random())",
        }
        _copy(db, "scans", own, f", {each} WHERE t.id = %(scan)s", given)
        db.execute(
            sql.SQL(
                "INSERT INTO scan_parents (scan_id, position, parent_id) "
                "SELECT {}, 0, {} FROM {} WHERE n > 1"
            ).format(*map(sql.SQL, (new("scan"), new("scan", "n - 1"), each))),
            given,
        )
        db.execute(
            sql.SQL("UPDATE branches SET head_scan_id = {} FROM {} WHERE branches.id = {}").format(
                *map(sql.SQL, (new("scan", "%(scans)s"), every, branch))
            ),
            given,
        )
        own = {"id": new("parsed"), "scan_id": new("scan")}
        _copy(db, "parsed_stacks", own, f", {each} WHERE t.scan_id = %(scan)s", given)
        own = {"id": new("scenario"), "scan_id": new("scan")}
        _copy(db, "scenarios", own, f", {each} WHERE t.id = %(scenario)s", given)
        own = {"id": new("run"), "scenario_id": new("scenario")}
        own["input_hash"] = "md5(%(seed)s || p::text || '/' || n::text)"
        _copy(db, "evaluations", own, f", {each} WHERE t.id = %(run)s", given)
        db.execute(
            sql.SQL(
                "UPDATE scans SET recorded_evaluation_id = {} FROM {} WHERE scans.id = {}"
            ).format(*map(sql.SQL, (new("run"), each, new("scan")))),
            given,
        )
        db.commit()
        db.autocommit = True
        db.execute("ANALYZE")


# -- the pages ---------------------------------------------------------------------------------


class Person:
    """Somebody who opens pages, with one connection pool as a browser has."""

    def __init__(self, http: httpx.AsyncClient, seen: Seen, org: str, places: list[Place]) -> None:
        """Use ``http``, note what it takes in ``seen`` and open ``places`` of ``org``."""
        self.http, self.seen, self.org, self.places = http, seen, org, places

    async def ask(self, address: str, body: dict[str, Any] | None = None) -> None:
        """Ask for one answer; anything but a success is noted."""
        self.seen.requests += 1
        try:
            way = "GET" if body is None else "POST"
            answer = await self.http.request(way, f"/api/v1{address}", json=body)
            if answer.status_code >= httpx.codes.BAD_REQUEST:
                self.seen.failed.append(f"{answer.status_code} {address.rsplit('/', 1)[-1]}")
        except httpx.HTTPError as e:
            self.seen.failed.append(f"{type(e).__name__} {address.rsplit('/', 1)[-1]}")

    async def page(self, name: str, *asked: Awaitable[None]) -> None:
        """Wait for all the answers of a page and note how long the last one took."""
        start = time.perf_counter()
        await asyncio.gather(*asked)
        self.seen.pages[name].append(time.perf_counter() - start)

    async def visit(self) -> None:
        """Open one page, more often the ones that people open more often."""
        at = random.choice(self.places)  # noqa: S311 - which page to open is no secret
        project, scan = f"/projects/{at.id}", f"/scans/{at.scan}"
        old, new = at.numbers
        load = {"scale": round(random.uniform(0.2, 5), 6)}  # noqa: S311

        def shell() -> list[Awaitable[None]]:
            """What every page asks for when it is opened from a link: who, where and what else."""
            return [self.ask(a) for a in ("/auth/me", "/orgs", f"/orgs/{self.org}/projects")]

        views: list[tuple[int, str, Callable[[], list[Awaitable[None]]]]] = [
            (2, "The list of projects", shell),
            (
                3,
                "A project",
                lambda: [
                    *shell(),
                    *(
                        self.ask(f"{project}/{part}")
                        for part in ("scans", "history?events=false&limit=50", "branches")
                    ),
                ],
            ),
            (
                3,
                "A scan: diagram, access and estimate",
                lambda: [
                    *shell(),
                    self.ask(f"{project}/scans"),
                    *(
                        self.ask(f"{scan}/{part}")
                        for part in ("graph", "access", "scenarios", "unknowns", "environments")
                    ),
                    self.ask(f"{project}/definition-sets"),
                    self.ask(f"{scan}/evaluate", {}),
                ],
            ),
            (
                4,
                "Another load in the scan, worked out",
                lambda: [self.ask(f"{scan}/evaluate", {"load_inputs": load})],
            ),
            (1, "History, the next 50", lambda: [self.ask(f"{project}/history?limit=50")]),
            (
                1,
                "Compare two scans",
                lambda: [self.ask(f"{project}/changes?from={old}&to={new}&same_inputs=false")],
            ),
        ]
        weights = [v[0] for v in views]
        _, name, asked = random.choices(views, weights)[0]  # noqa: S311
        await self.page(name, *asked())

    async def work(self, until: float) -> None:
        """Open pages and read them until the time is over."""
        await asyncio.sleep(random.uniform(0, READING[1]))  # noqa: S311 - not all at once
        while time.perf_counter() < until:
            await self.visit()
            await asyncio.sleep(random.uniform(*READING))  # noqa: S311


async def upload(http: httpx.AsyncClient, seen: Seen, project: str, archive: Path) -> None:
    """Upload a zip and note how long it takes until the scan has its price."""
    start = time.perf_counter()
    files = {"file": (archive.name, archive.read_bytes(), "application/zip")}
    sent = await http.post(f"/api/v1/projects/{project}/scans/upload", files=files)
    if sent.is_error:
        seen.failed.append(f"{sent.status_code} upload")
        return
    scan = sent.json()["id"]
    while (state := (await http.get(f"/api/v1/scans/{scan}")).json()["status"]) != "done":
        if state == "failed":
            seen.failed.append("a scan failed")
            return
        await asyncio.sleep(0.25)
    seen.pages["An upload, until its price is there"].append(time.perf_counter() - start)


async def uploads(
    http: httpx.AsyncClient, seen: Seen, given: argparse.Namespace, at: Place
) -> None:
    """Upload the zip again and again, each a while after the last one was sent."""
    async with asyncio.TaskGroup() as tasks:
        for _ in range(int(given.seconds / given.upload_every)):
            tasks.create_task(upload(http, seen, at.id, given.upload))
            await asyncio.sleep(given.upload_every)


# -- the measurement ---------------------------------------------------------------------------


def _table(seen: Seen, people: int, seconds: float) -> str:
    lines = [
        f"{people} people, {seconds:.0f} s, {seen.requests:,} requests, {len(seen.failed)} failed",
        "",
        "| Page | Opened | Half are faster than | 95% are faster than | Slowest |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for name, times in sorted(seen.pages.items()):
        cuts = (
            statistics.quantiles(times, n=20, method="inclusive") if len(times) > 1 else times * 19
        )
        shown = " | ".join(f"{t * 1000:,.0f} ms" for t in (cuts[9], cuts[18], max(times)))
        lines.append(f"| {name} | {len(times)} | {shown} |")
    if seen.failed:
        lines += ["", *sorted(set(seen.failed))]
    return "\n".join(lines) + "\n\n"


async def measure(given: argparse.Namespace) -> None:
    """Sign in, choose the projects and let people work, one group size after the other."""
    limits = httpx.Limits(max_connections=None)
    async with httpx.AsyncClient(
        base_url=given.address, verify=not given.insecure, timeout=60, limits=limits
    ) as http:
        who = {"email": given.email, "password": os.environ["STACKWEIGHT_PASSWORD"]}
        (await http.post("/api/v1/auth/login", json=who)).raise_for_status()
        http.headers["X-CSRF-Token"] = http.cookies["sw_csrf"]
        orgs = (await http.get("/api/v1/orgs")).raise_for_status().json()
        org = next(o["id"] for o in orgs if o["slug"] == given.org)
        listed = (await http.get(f"/api/v1/orgs/{org}/projects")).raise_for_status().json()
        mine = [p for p in listed if p["slug"].startswith(given.project)]
        places = []
        for p in random.sample(mine, min(len(mine), 40)):
            scans = (await http.get(f"/api/v1/projects/{p['id']}/scans")).raise_for_status().json()
            if len(scans) > 1:
                newest = sorted(scans, key=lambda s: -s["number"])
                numbers = (newest[1]["number"], newest[0]["number"])
                places.append(Place(p["id"], p["slug"], newest[0]["id"], numbers))
        sys.stdout.write(f"{len(listed):,} projects in the list, {len(places)} of them opened\n\n")
        # The first evaluation of every process reads the catalog and the prices; people come later.
        first = Person(http, Seen(), org, places)
        for _ in range(3):
            await asyncio.gather(
                *(
                    first.ask(f"/scans/{at.scan}/evaluate", {"load_inputs": {"scale": 1 + i / 1e3}})
                    for i, at in enumerate(places[:8], start=random.randrange(1000))  # noqa: S311
                )
            )
        for people in given.people:
            seen = Seen()
            until = time.perf_counter() + given.seconds
            async with asyncio.TaskGroup() as tasks:
                for _ in range(people):
                    tasks.create_task(Person(http, seen, org, places).work(until))
                if given.upload is not None:
                    tasks.create_task(uploads(http, seen, given, places[0]))
            sys.stdout.write(_table(seen, people, given.seconds))
            sys.stdout.flush()


def main() -> None:
    """Read the arguments, fill the database when asked to, and measure."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("address", help="where Stackweight runs, for example https://localhost")
    parser.add_argument(
        "--email", required=True, help="an account; its password in the environment"
    )
    parser.add_argument("--org", required=True, help="the organisation, as in its address")
    parser.add_argument("--project", required=True, help="a project whose newest scan has a price")
    parser.add_argument("--people", type=int, nargs="+", default=[10, 25, 50])
    parser.add_argument("--seconds", type=float, default=60, help="how long each group works")
    parser.add_argument("--upload", type=Path, help="a zip to upload while they work")
    parser.add_argument("--upload-every", type=float, default=10, help="seconds between uploads")
    parser.add_argument("--fill", type=int, nargs=2, metavar=("PROJECTS", "SCANS"))
    parser.add_argument("--database", help="the test server's PostgreSQL, for --fill")
    parser.add_argument(
        "--insecure", action="store_true", help="take a certificate made on the spot"
    )
    given = parser.parse_args()
    if urlsplit(given.address).scheme not in ("http", "https"):
        parser.error("the address starts with https:// or http://")
    if given.fill:
        if not given.database:
            parser.error("--fill needs --database")
        fill(given.database, given.project, *given.fill)
    asyncio.run(measure(given))


if __name__ == "__main__":
    main()
