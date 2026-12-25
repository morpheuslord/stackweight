"""Branches, merges, tags and bringing a version back."""

from decimal import Decimal
from typing import Any

from server_support.actors import Actor, services
from server_support.history import (
    BUSIER,
    LOAD,
    Repo,
    code,
    read,
    run_jobs,
    server,
    system,
)
from server_support.scans import agent_token, bearer, gzip_json, queued
from sqlalchemy import select

from stackweight_server.db.models import AuditEvent
from stackweight_server.jobs.runtime import upload_path
from stackweight_server.rbac.permissions import AgentKeyScope


async def _branch(repo: Repo, name: str, start: str = "main") -> dict[str, Any]:
    response = await repo.send("POST", "branches", {"name": name, "from": start})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def _named(repo: Repo) -> dict[str, dict[str, Any]]:
    return {b["name"]: b for b in await repo.get("branches")}


async def _actions(repo: Repo) -> list[str]:
    async with services(repo.app).sessionmaker() as db:
        return list((await db.execute(select(AuditEvent.action))).scalars())


async def test_a_branch_starts_where_it_is_told(repo: Repo) -> None:
    first = await repo.commit(code(server()))
    second = await repo.commit(code(server(size="t3.small")))
    for start in (first["id"], "1", "#1", first["short_id"]):
        made = await _branch(repo, f"from-{start.strip('#')[:4]}x{len(start)}", start)
        assert made["from_number"] == 1
        assert made["head"]["id"] == first["id"]
        assert (made["ahead"], made["behind"]) == (0, 1)
        assert Decimal(made["delta_usd"]) == Decimal("-7.3")
    assert (await _branch(repo, "newest"))["head"]["id"] == second["id"]
    assert "branch.created" in await _actions(repo)


async def test_what_a_branch_may_be_called(repo: Repo) -> None:
    await repo.commit(code(server()))
    await _branch(repo, "team/try-1")
    taken = await repo.send("POST", "branches", {"name": "main", "from": "main"})
    assert (taken.status_code, taken.json()["code"]) == (409, "branch_exists")
    for name in ("12", "../x", "a b", "", "-x", "x" * 101, "abc1234"):
        refused = await repo.send("POST", "branches", {"name": name, "from": "main"})
        assert refused.status_code == 422, name
    nowhere = await repo.send("POST", "branches", {"name": "y", "from": "99"})
    assert (nowhere.status_code, nowhere.json()["code"]) == (404, "ref_not_found")
    await repo.send("PUT", "tags/v1", {"scan": "main"})
    clash = await repo.send("POST", "branches", {"name": "v1", "from": "main"})
    assert (clash.status_code, clash.json()["code"]) == (409, "name_taken")
    other = await repo.send("PUT", "tags/main", {"scan": "main"})
    assert (other.status_code, other.json()["code"]) == (409, "branch_exists")


async def test_an_empty_main_has_nothing_to_start_from(repo: Repo) -> None:
    refused = await repo.send("POST", "branches", {"name": "x", "from": "main"})
    assert (refused.status_code, refused.json()["code"]) == (409, "empty_branch")


async def test_rename_close_and_open(repo: Repo) -> None:
    await repo.commit(code(server()))
    made = await _branch(repo, "try")
    url = f"/api/v1/branches/{made['id']}"
    renamed = await repo.send("PATCH", url, {"name": "tried", "state": "closed"})
    assert (renamed.json()["name"], renamed.json()["state"]) == ("tried", "closed")
    push = await repo.push(code(server(size="t3.small")), branch="tried")
    assert (push.status_code, push.json()["code"]) == (409, "branch_closed")
    opened = await repo.send("PATCH", url, {"state": "open"})
    assert opened.json()["state"] == "open"
    clash = await repo.send("PATCH", url, {"name": "main"})
    assert clash.json()["code"] == "branch_exists"
    assert "branch.updated" in await _actions(repo)


async def test_main_is_protected(repo: Repo) -> None:
    await repo.commit(code(server()))
    url = f"/api/v1/branches/{await repo.main_id()}"
    closed = await repo.send("PATCH", url, {"state": "closed"}, repo.world.maintainer)
    assert (closed.status_code, closed.json()["code"]) == (409, "protected")
    deleted = await repo.send("DELETE", url, None, repo.world.maintainer)
    assert (deleted.status_code, deleted.json()["code"]) == (409, "protected")
    assert (await repo.send("PATCH", url, {"name": "trunk"})).status_code == 403
    renamed = await repo.send("PATCH", url, {"name": "trunk"}, repo.world.maintainer)
    assert renamed.json()["name"] == "trunk"
    # Whatever it is called, a push that names no branch goes there.
    async with repo.agent() as http:
        document = read(repo.tmp, code(server(size="t3.small"))).model_dump_json().encode()
        plain = await http.post(repo.url("scans/agent"), content=gzip_json(document))
    assert plain.json()["branch"] == "trunk"


async def test_deleting_a_branch_keeps_its_scans(repo: Repo) -> None:
    await repo.commit(code(server()))
    made = await _branch(repo, "try")
    scan = await repo.commit(code(server(size="t3.small")), branch="try", load_yaml=LOAD)
    url = f"/api/v1/branches/{made['id']}"
    refused = await repo.send("DELETE", url)
    assert (refused.status_code, refused.json()["code"]) == (409, "not_merged")
    assert refused.json()["scans"] == 1
    assert (await repo.send("DELETE", url, params={"force": "true"})).status_code == 204
    assert list(await _named(repo)) == ["main"]
    assert (await repo.get(f"/api/v1/scans/{scan['id']}"))["branch"] is None
    # Its load version does not become everybody's.
    assert await repo.get("load/versions") == []


async def test_a_branch_nobody_changed_can_be_deleted(repo: Repo) -> None:
    await repo.commit(code(server()))
    made = await _branch(repo, "same")
    assert (await repo.send("DELETE", f"/api/v1/branches/{made['id']}")).status_code == 204


async def test_who_may_change_the_history(repo: Repo) -> None:
    await repo.commit(code(server()))
    made = await _branch(repo, "try")
    await repo.commit(code(server(size="t3.small")), branch="try")
    calls: list[tuple[str, str, object]] = [
        ("POST", "branches", {"name": "x", "from": "main"}),
        ("PATCH", f"/api/v1/branches/{made['id']}", {"name": "y"}),
        ("DELETE", f"/api/v1/branches/{made['id']}", None),
        ("POST", "merges", {"from": "try", "into": "main"}),
        ("PUT", "tags/v1", {"scan": "main"}),
        ("DELETE", "tags/v1", None),
        ("POST", "restores", {"scan": "1", "branch": "try"}),
    ]
    refused: list[tuple[Actor, int]] = [
        (repo.world.viewer, 403),  # type: ignore[list-item]
        (repo.world.member, 404),
        (repo.world.other_admin, 404),
    ]
    for actor, status in refused:
        for method, path, body in calls:
            response = await repo.send(method, path, body, actor)
            assert response.status_code == status, (method, path, actor.user.email)
    weak = await agent_token(
        repo.app, repo.project, (AgentKeyScope.SCAN_SUBMIT, AgentKeyScope.RESULTS_READ)
    )
    async with bearer(repo.app, weak) as http:
        blocked = await http.post(repo.url("branches"), json={"name": "x", "from": "main"})
        assert blocked.json()["code"] == "agent_key_scope_missing"
    async with repo.agent() as http:
        allowed = await http.post(repo.url("branches"), json={"name": "x", "from": "main"})
        assert allowed.status_code == 201


async def test_the_live_mark_needs_a_maintainer(repo: Repo) -> None:
    first = await repo.commit(code(server()))
    refused = await repo.send("PUT", "tags/live", {"scan": "1"})
    assert refused.status_code == 403
    put = await repo.send("PUT", "tags/live", {"scan": "1"}, repo.world.maintainer)
    assert put.status_code == 200, put.text
    assert (await repo.get(f"/api/v1/scans/{first['id']}"))["live"] is True
    second = await repo.commit(code(server(size="t3.small")))
    moved = await repo.send("PUT", "tags/live", {"scan": "main"}, repo.world.maintainer)
    assert moved.json()["number"] == 2
    scans = {s["id"]: s for s in await repo.get("scans")}
    assert [scans[i]["live"] for i in (first["id"], second["id"])] == [False, True]
    assert (await repo.send("DELETE", "tags/live")).status_code == 403
    async with repo.agent() as http:
        assert (await http.delete(repo.url("tags/live"))).status_code == 403
    gone = await repo.send("DELETE", "tags/live", None, repo.world.maintainer)
    assert gone.status_code == 204


async def test_tags(repo: Repo) -> None:
    first = await repo.commit(code(server()))
    assert (await repo.send("PUT", "tags/v1.0", {"scan": "main"})).status_code == 200
    assert [t["name"] for t in await repo.get("tags")] == ["v1.0"]
    assert (await repo.get(f"/api/v1/scans/{first['id']}"))["tags"] == ["v1.0"]
    made = await _branch(repo, "from-tag", "v1.0")
    assert made["head"]["id"] == first["id"]
    assert (await repo.send("DELETE", "tags/v1.0")).status_code == 204
    missing = await repo.send("DELETE", "tags/v1.0")
    assert (missing.status_code, missing.json()["code"]) == (404, "tag_not_found")
    assert {"tag.set", "tag.removed"} <= set(await _actions(repo))


# -- merging -------------------------------------------------------------------------------------


async def _two_sides(repo: Repo) -> None:
    """``main`` changes base, ``photos`` adds a deployment."""
    base = system(repo.tmp, {"base": code(server())})
    await repo.commit(base)
    await _branch(repo, "photos")
    both = {"base": code(server()), "photos": code(server("worker", "t3.small"))}
    await repo.commit(system(repo.tmp, both), branch="photos")


async def test_a_merge_takes_what_each_side_changed(repo: Repo) -> None:
    await _two_sides(repo)
    await repo.commit(system(repo.tmp, {"base": code(server(size="t3.medium"))}))
    look = await repo.send("POST", "merges", {"from": "photos", "dry_run": True})
    assert look.status_code == 200, look.text
    assert look.json()["conflicts"] == []
    assert look.json()["scan"] is None
    assert Decimal(look.json()["change"]["delta_usd"]) == Decimal("14.6")
    assert len(await repo.get("scans")) == 3
    done = await repo.send("POST", "merges", {"from": "photos", "message": "Photos"})
    assert done.status_code == 200, done.text
    await run_jobs(repo.app)
    scan = await repo.get(f"/api/v1/scans/{done.json()['scan']['id']}")
    assert (scan["source"], scan["message"], scan["branch"]) == ("merge", "Photos", "main")
    assert len(scan["parents"]) == 2
    assert Decimal(scan["total_usd"]) == Decimal("43.8")
    branches = await _named(repo)
    assert branches["photos"]["state"] == "merged"
    assert branches["photos"]["merged_into_number"] == scan["number"]
    assert branches["photos"]["ahead"] == 0
    assert "branch.merged" in await _actions(repo)
    again = await repo.send("POST", "merges", {"from": "photos"})
    assert (again.status_code, again.json()["code"]) == (409, "nothing_to_merge")


async def test_a_conflict_waits_for_a_choice(repo: Repo) -> None:
    await repo.commit(code(server()))
    await _branch(repo, "try")
    await repo.commit(code(server(size="t3.small")), branch="try")
    await repo.commit(code(server(size="t3.medium")))
    look = await repo.send("POST", "merges", {"from": "try", "dry_run": True})
    assert look.status_code == 200
    assert [c["key"] for c in look.json()["conflicts"]] == ["base"]
    assert look.json()["change"] is None
    refused = await repo.send("POST", "merges", {"from": "try"})
    assert (refused.status_code, refused.json()["code"]) == (409, "merge_conflict")
    assert refused.json()["conflicts"][0]["key"] == "base"
    assert len(await repo.get("scans")) == 3
    done = await repo.send("POST", "merges", {"from": "try", "choices": {"base": "theirs"}})
    assert done.status_code == 200, done.text
    await run_jobs(repo.app)
    scan = await repo.get(f"/api/v1/scans/{done.json()['scan']['id']}")
    assert Decimal(scan["total_usd"]) == Decimal("14.6")
    bad = await repo.send("POST", "merges", {"from": "try", "choices": {"base": "mine"}})
    assert bad.status_code == 422


async def test_merges_that_make_no_sense(repo: Repo) -> None:
    await repo.commit(code(server()))
    await _branch(repo, "try")
    itself = await repo.send("POST", "merges", {"from": "main", "into": "main"})
    assert (itself.status_code, itself.json()["code"]) == (422, "same_branch")
    nothing = await repo.send("POST", "merges", {"from": "try"})
    assert nothing.json()["code"] == "nothing_to_merge"
    missing = await repo.send("POST", "merges", {"from": "nowhere"})
    assert missing.status_code == 404
    waiting = queued(repo.app)
    assert waiting == []


async def test_a_load_definition_is_merged_with_its_branch(repo: Repo) -> None:
    await repo.commit(code(server()), load_yaml=LOAD)
    await _branch(repo, "busy")
    pushed = await repo.commit(code(server(size="t3.medium")), branch="busy", load_yaml=BUSIER)
    on_branch = await repo.get(f"/api/v1/scans/{pushed['id']}")
    assert on_branch["holds_users"] == 800
    versions = await repo.get("load/versions")
    assert [(v["version"], v["branch"], v["in_use"]) for v in versions] == [
        (2, "busy", False),
        (1, None, True),
    ]
    done = await repo.send("POST", "merges", {"from": "busy", "message": "Busier"})
    assert done.status_code == 200, done.text
    await run_jobs(repo.app)
    versions = await repo.get("load/versions")
    assert (versions[0]["version"], versions[0]["branch"], versions[0]["in_use"]) == (3, None, True)
    # A later push on main without a definition uses the merged one.
    again = await repo.send("POST", "merges", {"from": "busy"})
    assert again.json()["code"] == "nothing_to_merge"


async def test_a_load_definition_changed_on_both_sides_is_a_conflict(repo: Repo) -> None:
    await repo.commit(code(server()), load_yaml=LOAD)
    await _branch(repo, "busy")
    await repo.commit(code(server()), branch="busy", load_yaml=BUSIER, message="b")
    other = LOAD.replace("value: 100", "value: 200")
    await repo.commit(code(server()), load_yaml=other, message="m")
    look = await repo.send("POST", "merges", {"from": "busy", "dry_run": True})
    assert [c["key"] for c in look.json()["conflicts"]] == ["load"]
    done = await repo.send("POST", "merges", {"from": "busy", "choices": {"load": "ours"}})
    assert done.status_code == 200
    await run_jobs(repo.app)
    assert (await repo.get("load/versions"))[0]["version"] == 3


# -- bringing back -------------------------------------------------------------------------------


async def test_restore_makes_a_new_scan(repo: Repo) -> None:
    first = await repo.commit(code(server()))
    second = await repo.commit(code(server(size="t3.medium")))
    folder = services(repo.app).settings
    kept = upload_path(folder, first["id"])
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_bytes(b"the files")
    back = await repo.send("POST", "restores", {"scan": "1"})
    assert back.status_code == 202, back.text
    await run_jobs(repo.app)
    scan = await repo.get(f"/api/v1/scans/{back.json()['id']}")
    assert (scan["source"], scan["message"]) == ("restore", "Bring back #1")
    assert scan["parents"] == [second["id"]]
    assert Decimal(scan["total_usd"]) == Decimal("7.3")
    assert upload_path(folder, scan["id"]).read_bytes() == b"the files"
    newest = await repo.send("POST", "restores", {"scan": "main"})
    assert (newest.status_code, newest.json()["code"]) == (409, "already_newest")
    assert "scan.restored" in await _actions(repo)


async def test_scans_a_key_makes_without_a_push_count_too(repo: Repo) -> None:
    await repo.commit(code(server()))
    await repo.commit(code(server(size="t3.small")))
    services(repo.app).settings.agent_submissions_per_hour = 2
    async with repo.agent() as http:
        refused = await http.post(repo.url("restores"), json={"scan": "1"})
    assert refused.status_code == 429
    assert (await repo.send("POST", "restores", {"scan": "1"})).status_code == 202


async def test_a_character_the_database_cannot_hold_is_refused(repo: Repo) -> None:
    await repo.commit(code(server()))
    await repo.commit(code(server("aws_instance", "second")))
    tries: list[tuple[str, str, object]] = [
        ("GET", "changes?from=main%00&to=1", None),
        ("GET", "history?branch=main%00", None),
        ("POST", "branches", {"name": "next", "from": "main\x00"}),
        ("POST", "merges", {"from": "main\x00", "into": "main"}),
        ("POST", "restores", {"scan": "1", "message": "a\x00b"}),
        ("PUT", "tags/v1", {"scan": "main\x00"}),
    ]
    for method, path, body in tries:
        response = await repo.send(method, path, body)
        assert response.status_code == 422, (path, response.text)
        assert response.json()["code"] == "bad_character"


async def test_a_branch_is_not_called_like_the_id_of_a_scan(repo: Repo) -> None:
    scan = await repo.commit(code(server()))
    made = await repo.send("POST", "branches", {"name": scan["id"], "from": "1"})
    assert made.status_code == 422, made.text
