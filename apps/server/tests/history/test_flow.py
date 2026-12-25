"""Following one action through the system over the API."""

from decimal import Decimal

from server_support.history import LOAD, Repo, code, server


async def test_the_flow_of_an_action(repo: Repo) -> None:
    scan = await repo.commit(code(server()), load_yaml=LOAD)
    url = f"/api/v1/scans/{scan['id']}/flow"
    found = await repo.get(url)
    assert (found["action"], found["actions"], found["per_s"]) == ("call_api", ["call_api"], 100)
    assert {i["name"]: i["value"] for i in found["inputs"]} == {"calls_per_user": 1, "users": 100}
    (hop,) = [h for h in found["hops"] if h["address"] == "aws_instance.api"]
    assert (hop["used"], hop["waits"], hop["provider"]) == (0.25, True, "aws")
    assert sum(Decimal(h["usd"]) for h in found["hops"] if h["usd"]) == Decimal(found["total_usd"])
    busier = await repo.get(f"{url}?action=call_api&scale=8")
    assert busier["per_s"] == 800
    assert busier["over"] == [hop["id"]]
    more = await repo.get(f"{url}?set=users=300&set=calls_per_user=2")
    assert more["per_s"] == 600
    assert {i["name"]: i["default"] for i in more["inputs"]} == {"calls_per_user": 1, "users": 100}


async def test_flows_that_cannot_be_followed(repo: Repo) -> None:
    bare = await repo.commit(code(server()))
    url = f"/api/v1/scans/{bare['id']}/flow"
    nothing = await repo.send("GET", url)
    assert (nothing.status_code, nothing.json()["code"]) == (409, "no_load")
    await repo.commit(code(server(size="t3.small")), load_yaml=LOAD)
    missing = await repo.send("GET", f"{url}?action=dance")
    assert (missing.status_code, missing.json()["code"]) == (404, "action_not_found")
    for change in ("users", "users=many", "users=-1", "users=nan", "users=1e308", "nope=1"):
        bad = await repo.send("GET", url, params={"set": change})
        assert (bad.status_code, bad.json()["code"]) == (422, "bad_value"), change
    for scale in ("0", "-1", "1001", "inf"):
        assert (await repo.send("GET", f"{url}?scale={scale}")).status_code == 422
    assert (await repo.send("GET", url, None, repo.world.member)).status_code == 404
