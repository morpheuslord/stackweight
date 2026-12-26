"""How the deployments of a system fit together, its copies, and its load versions."""

from decimal import Decimal
from typing import Any

from httpx import Response
from server_support.history import BUSIER, LOAD, Repo, code, run_jobs, server, system
from server_support.scans import queued

BUCKET = 'resource "aws_s3_bucket" "media" {\n  bucket = "shop-media"\n}\n'
GROUP = """resource "aws_launch_template" "api" {
  image_id      = "ami-1"
  instance_type = "t3.micro"
}

resource "aws_autoscaling_group" "api" {
  min_size            = 2
  max_size            = 9
  vpc_zone_identifier = ["subnet-1"]
  launch_template {
    id = aws_launch_template.api.id
  }
}

resource "aws_autoscaling_policy" "cpu" {
  name                   = "cpu"
  policy_type            = "TargetTrackingScaling"
  autoscaling_group_name = aws_autoscaling_group.api.name
  target_tracking_configuration {
    target_value = 60
    predefined_metric_specification {
      predefined_metric_type = "ASGAverageCPUUtilization"
    }
  }
}
"""


async def _three(repo: Repo, **fields: Any) -> dict[str, Any]:
    """A base, a part beside it that declares the same bucket, and a staging copy."""
    parts = {
        "base": code(server(), BUCKET),
        "photos": code(server("worker", "t3.small"), BUCKET),
        "staging": code(server("api2")),
    }
    return await repo.commit(system(repo.tmp, parts), **fields)


async def _put(
    repo: Repo, body: dict[str, Any], version: int | None, who: str = "maintainer"
) -> Response:
    headers = {} if version is None else {"If-Match": f'"{version}"'}
    return await repo.send("PUT", "deployments", body, getattr(repo.world, who), headers=headers)


async def test_deployments_of_an_empty_project(repo: Repo) -> None:
    found = await repo.get("deployments")
    assert found["scan_id"] is None
    assert found["deployments"] == []
    assert found["version"] == 0


async def test_every_deployment_has_its_part_of_the_total(repo: Repo) -> None:
    scan = await _three(repo)
    found = await repo.get("deployments")
    assert found["number"] == scan["number"]
    by_name = {d["name"]: d for d in found["deployments"]}
    assert {n: Decimal(d["total_usd"]) for n, d in by_name.items()} == {
        "base": Decimal("7.3"),
        "photos": Decimal("14.6"),
        "staging": Decimal("7.3"),
    }
    assert Decimal(found["total_usd"]) == Decimal("29.2")
    assert Decimal(found["shared_usd"]) == 0
    assert {d["role"] for d in by_name.values()} == {"live"}
    (overlap,) = found["overlaps"]
    assert overlap["owner"] == "base"
    assert [c["deployment"] for c in overlap["choices"]] == ["base", "photos"]
    assert overlap["decided"] is False
    assert (await repo.get(f"/api/v1/scans/{scan['id']}/copies")) == []


async def test_each_deployment_says_what_scales_in_it(repo: Repo) -> None:
    parts = {"base": code(server(), GROUP), "staging": code(server("api2"))}
    await repo.commit(system(repo.tmp, parts))
    by_name = {d["name"]: d for d in (await repo.get("deployments"))["deployments"]}
    (group,) = by_name["base"]["scaling"]
    assert (group["now"], group["low"], group["high"], group["unit"]) == (2, 2, 9, "instances")
    assert [(t["metric"], t["target"]) for t in group["triggers"]] == [("cpu", 60)]
    assert by_name["staging"]["scaling"] == []


async def test_a_copy_leaves_the_total_and_gets_its_own(repo: Repo) -> None:
    scan = await _three(repo, load_yaml=LOAD)
    changed = await _put(repo, {"roles": {"staging": "copy"}, "copy_of": {"staging": "base"}}, 0)
    assert changed.status_code == 200, changed.text
    assert changed.headers["etag"] == '"1"'
    assert queued(repo.app)[0][0] == "refresh_project"
    await run_jobs(repo.app)
    found = await repo.get("deployments")
    assert Decimal(found["total_usd"]) == Decimal("21.9")
    staging = next(d for d in found["deployments"] if d["name"] == "staging")
    assert (staging["role"], staging["copy_of"]) == ("copy", "base")
    assert Decimal(staging["total_usd"]) == Decimal("7.3")
    (copy,) = await repo.get(f"/api/v1/scans/{scan['id']}/copies")
    assert (copy["name"], Decimal(copy["total_usd"]), copy["resources"]) == (
        "staging",
        Decimal("7.3"),
        1,
    )
    # The load names the live server; the copy's own server takes it, as on the command line.
    assert copy["capacity"]["holds_users"] > 0
    assert copy["capacity"]["users"] == 100
    # The new total is an event, and the scan shows the role at once.
    rows = (await repo.get("history"))["rows"]
    assert (rows[0]["kind"], Decimal(rows[0]["delta_usd"])) == ("settings", Decimal("-7.3"))
    roles = {d["name"]: d["role"] for d in rows[1]["scan"]["deployments"]}
    assert roles["staging"] == "copy"
    # The next push keeps the decision without saying it again.
    await _three(repo, message="again")
    assert Decimal((await repo.get("deployments"))["total_usd"]) == Decimal("21.9")


async def test_who_owns_an_overlap_can_be_changed(repo: Repo) -> None:
    await _three(repo)
    address = (await repo.get("deployments"))["overlaps"][0]["address"]
    changed = await _put(repo, {"owners": {address: "photos"}}, 0)
    (overlap,) = changed.json()["overlaps"]
    assert (overlap["owner"], overlap["decided"]) == ("photos", True)
    two = await _put(repo, {"owners": {address: "both"}}, 1)
    assert two.json()["overlaps"] == []
    assert two.json()["settings"]["owners"] == {address: "both"}


async def test_settings_are_not_overwritten_blindly(repo: Repo) -> None:
    await _three(repo)
    body = {"roles": {"staging": "copy"}}
    assert (await _put(repo, body, None)).status_code == 428
    assert (await _put(repo, body, 0)).status_code == 200
    late = await _put(repo, {}, 0)
    assert (late.status_code, late.json()["code"], late.json()["version"]) == (
        409,
        "version_conflict",
        1,
    )
    assert (await _put(repo, {}, 7)).status_code == 409
    assert (await _put(repo, {}, 1)).json()["version"] == 2


async def test_settings_that_make_no_sense(repo: Repo) -> None:
    await _three(repo)
    itself = await _put(repo, {"copy_of": {"base": "base"}}, 0)
    assert (itself.status_code, itself.json()["code"]) == (422, "copy_of_itself")
    all_copies = {"roles": dict.fromkeys(("base", "photos", "staging"), "copy")}
    nothing = await _put(repo, all_copies, 0)
    assert (nothing.status_code, nothing.json()["code"]) == (422, "nothing_live")
    assert (await _put(repo, {"roles": {"base": "spare"}}, 0)).status_code == 422
    assert (await _put(repo, {"surprise": 1}, 0)).status_code == 422
    many = {"roles": {f"d{i}": "live" for i in range(201)}}
    assert (await _put(repo, many, 0)).status_code == 422


async def test_only_maintainers_change_how_deployments_fit(repo: Repo) -> None:
    assert (await _put(repo, {}, 0, "editor")).status_code == 403
    assert (await _put(repo, {}, 0, "viewer")).status_code == 403
    assert (await _put(repo, {}, 0, "other_admin")).status_code == 404
    async with repo.agent() as http:
        refused = await http.put(repo.url("deployments"), json={}, headers={"If-Match": '"0"'})
    assert refused.json()["code"] == "agent_key_scope_missing"


async def test_load_versions(repo: Repo) -> None:
    first = await repo.commit(code(server()), load_yaml=LOAD, message="Start")
    second = await repo.commit(code(server()), load_yaml=BUSIER, message="More users")
    newest, oldest = await repo.get("load/versions")
    assert (newest["message"], newest["in_use"], newest["author"]["name"]) == (
        "More users",
        True,
        "ci",
    )
    lines = [(x["op"], x["text"]) for h in newest["diff"] for x in h["lines"] if x["op"] != " "]
    assert lines == [
        ("-", "  users: {kind: count, value: 100}"),
        ("+", "  users: {kind: count, value: 400}"),
    ]
    assert [s["number"] for s in oldest["used_by"]] == [first["number"]]
    assert [s["number"] for s in newest["used_by"]] == [second["number"]]
    change = await repo.get("load/changes?from=1&to=v2")
    assert change["keys"] == [{"key": "users", "before": "100", "after": "400"}]
    assert change["scan"]["number"] == 2
    assert Decimal(change["delta_usd"]) == 0
    assert (change["holds_before"], change["holds_after"]) == (400, 400)
    by_id = await repo.get(f"load/changes?from={oldest['id']}&to={newest['id']}")
    assert by_id == change
    missing = await repo.send("GET", "load/changes?from=1&to=9")
    assert (missing.status_code, missing.json()["code"]) == (404, "load_version_not_found")
    refused = await repo.send("GET", "load/changes?from=1&to=2", None, repo.world.member)
    assert refused.status_code == 404
