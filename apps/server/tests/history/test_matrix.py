"""Matrix 5 on the server: many versions, each with its own load, and what becomes of them.

A micro or a small server has two processors and a medium one four (made up), so with 5 ms a
call it holds 400 or 800 users, and half of that with 10 ms. Every scan has to keep the total and
the figure of its own code and its own load, whatever else was sent before the worker came.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import pytest
from server_support.actors import client_for, services
from server_support.history import HOURLY, LOAD, Repo, code, run_jobs, server, set_prices, system
from support.full_matrix import some

MONTH = 730
HOLDS = {"t3.micro": 400, "t3.small": 400, "t3.medium": 800}
SIZES = ("t3.micro", "t3.small", "t3.medium")

LATE = pytest.mark.xfail(
    reason="finding 30 of the docs check: a late worker uses the newest load for every scan"
)

type Push = tuple[str, int, int]
"""A size, the users and the milliseconds a call takes."""


def load(users: int, ms: int = 5) -> str:
    """Return the load of ``users`` who call once a second each."""
    return LOAD.replace("value: 100", f"value: {users}").replace("cpu_ms: 5", f"cpu_ms: {ms}")


def monthly(*sizes: str) -> Decimal:
    """Return what these servers cost a month, by hand."""
    return sum((Decimal(HOURLY[size]) * MONTH for size in sizes), Decimal(0))


def ten() -> list[Push]:
    """Ten pushes, no two alike."""
    return [(SIZES[n % 3], 40 * (n + 1), 5 if n % 2 else 10) for n in range(10)]


async def _shown(repo: Repo, scan: str) -> dict[str, Any]:
    found: dict[str, Any] = await repo.get(f"/api/v1/scans/{scan}")
    return found


async def _check(repo: Repo, ids: Sequence[str], pushes: Sequence[Push]) -> None:
    for scan, (size, users, ms) in zip(ids, pushes, strict=True):
        shown = await _shown(repo, scan)
        assert Decimal(shown["total_usd"]) == monthly(size), (size, users, ms)
        assert shown["holds_users"] == pytest.approx(HOLDS[size] * 5 / ms), (size, users, ms)


async def _send(repo: Repo, pushes: Sequence[Push], **fields: Any) -> list[str]:
    """Push one after the other and leave the work to be done."""
    ids = []
    for n, (size, users, ms) in enumerate(pushes):
        text = code(server(size=size))
        body = await repo.commit(
            text, run=False, load_yaml=load(users, ms), message=f"{n}", **fields
        )
        ids.append(str(body["id"]))
    return ids


@pytest.mark.parametrize("count", some([2, 5, 10], [5]))
async def test_a_worker_that_keeps_up(repo: Repo, count: int) -> None:
    ids = []
    for push in ten()[:count]:
        ids += await _send(repo, [push])
        await run_jobs(repo.app)
    await _check(repo, ids, ten()[:count])


@LATE
@pytest.mark.parametrize("count", some([2, 5, 10], [5]))
async def test_a_worker_that_comes_late(repo: Repo, count: int) -> None:
    ids = await _send(repo, ten()[:count])
    await run_jobs(repo.app)
    await _check(repo, ids, ten()[:count])


@LATE
async def test_the_same_load_again_later(repo: Repo) -> None:
    """The first load comes back in the third push, and the second scan keeps the other one."""
    pushes: list[Push] = [("t3.micro", 100, 5), ("t3.micro", 100, 10), ("t3.small", 100, 5)]
    ids = await _send(repo, pushes)
    await run_jobs(repo.app)
    await _check(repo, ids, pushes)


@LATE
async def test_pushes_on_three_branches_at_once(repo: Repo) -> None:
    first = await _send(repo, [("t3.micro", 100, 5)])
    await run_jobs(repo.app)
    for name in ("one", "two"):
        made = await repo.send("POST", "branches", {"name": name, "from": "main"})
        assert made.status_code == 201, made.text
    pushes = ten()[1:7]
    ids = []
    for n, push in enumerate(pushes):
        ids += await _send(repo, [push], branch=("main", "one", "two")[n % 3])
    await run_jobs(repo.app)
    await _check(repo, [*first, *ids], [("t3.micro", 100, 5), *pushes])


@LATE
async def test_pushes_that_arrive_together(repo: Repo) -> None:
    """All of them are taken, one after the other, and each keeps its content."""
    pushes = ten()[:6]
    answers = await asyncio.gather(
        *(
            repo.push(code(server(size=s)), load_yaml=load(u, ms), message=f"{u}")
            for s, u, ms in pushes
        )
    )
    assert [a.status_code for a in answers] == [202] * 6
    bodies = [a.json() for a in answers]
    assert sorted(b["number"] for b in bodies) == [1, 2, 3, 4, 5, 6]
    await run_jobs(repo.app)
    await _check(repo, [str(b["id"]) for b in bodies], pushes)


@pytest.mark.parametrize(("one", "two"), some([(1, 2), (1, 5), (2, 4), (5, 1), (3, 3)], [(2, 4)]))
async def test_any_two_versions(repo: Repo, one: int, two: int) -> None:
    """The steps add up to the difference, and the other way round to minus it."""
    pushes = ten()[:5]
    for push in pushes:
        await _send(repo, [push])
        await run_jobs(repo.app)
    deltas = []
    for a, b in ((one, two), (two, one)):
        path = f"changes?from={a}&to={b}"
        async with client_for(repo.app, repo.world.viewer) as http:
            asked = await http.get(repo.url(path))  # starts the work when it is not done yet
        assert asked.status_code in (200, 202), asked.text
        await run_jobs(repo.app)
        change = await repo.get(path)
        deltas.append(Decimal(change["delta_usd"]))
        assert sum((Decimal(s["usd"] or 0) for s in change["steps"]), Decimal(0)) == deltas[-1]
    assert deltas[0] == monthly(pushes[two - 1][0]) - monthly(pushes[one - 1][0])
    assert deltas[1] == -deltas[0]


async def test_an_old_version_brought_back_has_its_load_too(repo: Repo) -> None:
    pushes: list[Push] = [("t3.medium", 100, 10), ("t3.micro", 300, 5)]
    for push in pushes:
        await _send(repo, [push])
        await run_jobs(repo.app)
    back = await repo.send("POST", "restores", {"scan": "1"})
    assert back.status_code == 202, back.text
    await run_jobs(repo.app)
    await _check(repo, [back.json()["id"]], pushes[:1])


async def test_prices_that_change_between_pushes(repo: Repo) -> None:
    """The newest scan follows the price list; the load it came with stays."""
    ids = await _send(repo, [("t3.small", 100, 10)])
    await run_jobs(repo.app)
    set_prices(repo.app, {**HOURLY, "t3.small": "0.03"})
    services(repo.app).jobs.reprice_baselines("aws", delay_ms=None)
    await run_jobs(repo.app)
    now = await repo.get("deployments")
    assert Decimal(now["total_usd"]) == Decimal("0.03") * MONTH
    await _check(repo, ids, [("t3.small", 100, 10)])  # the history keeps what it cost then


async def test_deployments_come_go_and_change_their_name(repo: Repo) -> None:
    base, photos = code(server()), code(server("worker", "t3.small"))
    steps: list[tuple[dict[str, str], tuple[str, ...]]] = [
        ({"base": base}, ("t3.micro",)),
        ({"base": base, "photos": photos}, ("t3.micro", "t3.small")),
        ({"base": base, "pictures": photos}, ("t3.micro", "t3.small")),
        ({"base": base}, ("t3.micro",)),
        ({"base": base, "photos": photos}, ("t3.micro", "t3.small")),
    ]
    ids = []
    for n, (parts, _) in enumerate(steps):
        text = load(100 + n)
        body = await repo.commit(system(repo.tmp, parts), run=False, load_yaml=text, message=f"{n}")
        ids.append(str(body["id"]))
    await run_jobs(repo.app)
    for scan, (_, sizes) in zip(ids, steps, strict=True):
        shown = await _shown(repo, scan)
        assert Decimal(shown["total_usd"]) == monthly(*sizes)
        assert shown["holds_users"] == pytest.approx(400)


async def test_a_merge_under_load(repo: Repo) -> None:
    base, photos = code(server()), code(server("worker", "t3.small"))
    await repo.commit(system(repo.tmp, {"base": base}), load_yaml=load(100))
    made = await repo.send("POST", "branches", {"name": "photos", "from": "main"})
    assert made.status_code == 201, made.text
    both = system(repo.tmp, {"base": base, "photos": photos})
    await repo.commit(both, branch="photos", load_yaml=load(100, 10))
    larger = system(repo.tmp, {"base": code(server(size="t3.medium"))})
    await repo.commit(larger)
    done = await repo.send("POST", "merges", {"from": "photos"})
    assert done.status_code == 200, done.text
    await run_jobs(repo.app)
    shown = await _shown(repo, done.json()["scan"]["id"])
    assert Decimal(shown["total_usd"]) == monthly("t3.medium", "t3.small")
    assert shown["holds_users"] == pytest.approx(400)  # 800 with 5 ms, and the branch says 10


async def test_a_copy_under_load(repo: Repo) -> None:
    parts = {"base": code(server(size="t3.medium")), "staging": code(server())}
    scan = await repo.commit(system(repo.tmp, parts), load_yaml=load(100))
    decided = {"roles": {"staging": "copy"}, "copy_of": {"staging": "base"}}
    headers = {"If-Match": '"0"'}
    done = await repo.send(
        "PUT", "deployments", decided, actor=repo.world.maintainer, headers=headers
    )
    assert done.status_code == 200, done.text
    await run_jobs(repo.app)
    now = await repo.get("deployments")
    assert Decimal(now["total_usd"]) == monthly("t3.medium")
    (copy,) = await repo.get(f"/api/v1/scans/{scan['id']}/copies")
    assert Decimal(copy["total_usd"]) == monthly("t3.micro")
