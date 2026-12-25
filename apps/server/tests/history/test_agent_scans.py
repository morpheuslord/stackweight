"""What the agent asks beside a push: figures before it, and what a scan holds."""

from decimal import Decimal

from server_support.history import BUSIER, LOAD, Repo, code, read, server
from server_support.scans import agent_token, bearer, gzip_json

from stackweight.models.parsed_stack import ParsedStack
from stackweight_server.rbac.permissions import AgentKeyScope


async def _preview(repo: Repo, text: str, **fields: object) -> dict[str, object]:
    import json

    body = {"format": 2, "stack": read(repo.tmp, text).model_dump(mode="json"), **fields}
    async with repo.agent() as http:
        found = await http.post(
            repo.url("scans/preview"), content=gzip_json(json.dumps(body).encode())
        )
    assert found.status_code == 200, found.text
    return found.json()  # type: ignore[no-any-return]


async def test_a_preview_shows_both_sides_and_saves_nothing(repo: Repo) -> None:
    alone = await _preview(repo, code(server()), load_yaml=LOAD)
    assert alone["before"] is None
    await repo.commit(code(server()), load_yaml=LOAD)
    found = await _preview(repo, code(server(size="t3.small")))
    assert Decimal(found["before"]["total_usd"]) == Decimal("7.3")  # type: ignore[index]
    assert Decimal(found["after"]["total_usd"]) == Decimal("14.6")  # type: ignore[index]
    assert found["after"]["holds_users"] > 0  # type: ignore[index]
    assert found["after"]["with_prices"] == ["aws"]  # type: ignore[index]
    assert len(await repo.get("scans")) == 1
    second = await repo.commit(code(server(size="t3.small")))
    shown = await repo.get(f"/api/v1/scans/{second['id']}")
    assert Decimal(shown["total_usd"]) == Decimal(found["after"]["total_usd"])  # type: ignore[index]


async def test_a_scan_gives_back_what_was_pushed(repo: Repo) -> None:
    stack = read(repo.tmp, code(server()))
    first = await repo.commit(stack, load_yaml=LOAD)
    second = await repo.commit(code(server(size="t3.small")), load_yaml=BUSIER)
    async with repo.agent() as http:
        one = await http.get(f"/api/v1/scans/{first['id']}/content")
        two = await http.get(f"/api/v1/scans/{second['id']}/content")
    assert one.json()["load_yaml"] == LOAD
    assert two.json()["load_yaml"] == BUSIER
    assert ParsedStack.model_validate(one.json()["stack"]).resources == stack.resources


async def test_a_key_that_only_sends_can_do_neither(repo: Repo) -> None:
    first = await repo.commit(code(server()))
    token = await agent_token(repo.app, repo.project, (AgentKeyScope.SCAN_SUBMIT,))
    async with bearer(repo.app, token) as http:
        content = await http.get(f"/api/v1/scans/{first['id']}/content")
        preview = await http.post(repo.url("scans/preview"), content=gzip_json(b"{}"))
    assert content.status_code == preview.status_code == 403
