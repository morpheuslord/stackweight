"""Sending: mail, Slack and a signed webhook, tries again, and what is never sent or shown."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from dramatiq.brokers.stub import StubBroker
from fastapi import FastAPI
from server_support.actors import services
from server_support.history import Repo, code, server
from sqlalchemy import select, update

from stackweight_server.alerts.send import TRIES, run_sender, send_due
from stackweight_server.db.models import AlertChannel, AlertDelivery, OrgMember
from stackweight_server.db.models.enums import AlertDeliveryStatus
from stackweight_server.logging import configure_logging
from stackweight_server.main import create_app

from .conftest import Outside

SECRET_URL = "https://hooks.example.com/services/T000/B000/s3cr3t-part"
SMALL, LARGE = code(server()), code(server(size="t3.medium"))


async def channel(repo: Repo, kind: str, **more: Any) -> dict[str, Any]:
    body = {"kind": kind, "name": f"My {kind}", **more}
    response = await repo.send("POST", "alerts/channels", body, repo.world.maintainer)
    assert response.status_code == 201, response.text
    out: dict[str, Any] = response.json()
    return out


async def over_budget(repo: Repo, *, message: str = "") -> None:
    """Raise one alert: the new scan is over the budget."""
    body = {"kind": "budget", "amount": "10"}
    made = await repo.send("POST", "alerts/rules", body, repo.world.maintainer)
    assert made.status_code == 201
    await repo.commit(SMALL)
    await repo.commit(LARGE, message=message)


async def rows(app: FastAPI) -> list[AlertDelivery]:
    async with services(app).sessionmaker() as db:
        found = await db.execute(select(AlertDelivery).order_by(AlertDelivery.id))
        return list(found.scalars())


async def later(app: FastAPI) -> None:
    """Let the wait of every message pass."""
    async with services(app).sessionmaker() as db:
        await db.execute(update(AlertDelivery).values(next_try_at=datetime.now(UTC)))
        await db.commit()


async def test_a_mail_goes_to_members_who_may_read_the_project(
    app: FastAPI, repo: Repo, outside: Outside
) -> None:
    await channel(repo, "email", emails=["Viewer@example.com", "editor@example.com"])
    await over_budget(repo, message="Bigger @here https://evil.example")
    async with services(app).sessionmaker() as db:
        assert repo.world.editor is not None
        left = OrgMember.user_id == repo.world.editor.id
        await db.execute(OrgMember.__table__.delete().where(left))  # type: ignore[attr-defined]
        await db.commit()
    assert await send_due(services(app)) == 2
    (mail,) = outside.mails
    assert mail["to"] == ["viewer@example.com"]
    assert mail["subject"] == "Api: Over the budget: $29 a month, and $10 is planned"
    text = str(mail["text"])
    assert "Scan 2, Bigger" in text
    assert "https://sw.test/acme/p/api/scans/" in text
    assert "https://sw.test/acme/p/api/alerts" in text
    assert "html" not in mail
    dropped = next(r for r in await rows(app) if r.receiver == "editor@example.com")
    assert dropped.status is AlertDeliveryStatus.DROPPED
    assert dropped.error == "This person can no longer read the project."


async def test_slack_gets_text_without_mentions(app: FastAPI, repo: Repo, outside: Outside) -> None:
    await channel(repo, "slack", url=SECRET_URL)
    await over_budget(repo, message="<!channel> *bold* @here <https://evil.example|click>")
    await send_due(services(app))
    (post,) = outside.posts
    assert post.url.host == outside.ip
    assert post.headers["Host"] == "hooks.example.com"
    assert post.url.path == "/services/T000/B000/s3cr3t-part"
    text = json.loads(post.content)["text"]
    first, second, link = text.split("\n")
    assert first == "*Api: Over the budget: $29 a month, and $10 is planned*"
    assert "<" not in second
    assert "@here" not in second
    assert link.startswith("<https://sw.test/acme/p/api/scans/")


async def test_a_webhook_is_signed_and_its_key_is_shown_once(
    app: FastAPI, repo: Repo, outside: Outside
) -> None:
    made = await channel(repo, "webhook", url=SECRET_URL)
    key = made["signing_key"]
    assert key.startswith("whsec_")
    await over_budget(repo)
    await send_due(services(app))
    (post,) = outside.posts
    stamp = post.headers["X-Stackweight-Timestamp"]
    assert abs(int(stamp) - datetime.now(UTC).timestamp()) < 60
    want = hmac.new(key.encode(), f"{stamp}.".encode() + post.content, hashlib.sha256)
    assert post.headers["X-Stackweight-Signature"] == f"v1={want.hexdigest()}"
    body = json.loads(post.content)
    assert body["id"] == post.headers["X-Stackweight-Delivery"]
    assert body["type"] == "alert.opened"
    assert body["project"]["name"] == "Api"
    assert body["alert"]["facts"] == {"after_usd": "29.2", "budget_usd": "10"}
    assert body["alert"]["scan"] == 2
    # When it is over, the same alert says so, once.
    await repo.commit(SMALL)
    await send_due(services(app))
    over = json.loads(outside.posts[1].content)
    assert (over["type"], over["alert"]["id"]) == ("alert.closed", body["alert"]["id"])
    assert "within the budget" in over["alert"]["ending"]
    assert await send_due(services(app)) == 0
    # The key and the address are nowhere to be read again.
    seen = json.dumps(await repo.get("alerts", repo.world.maintainer))
    seen += json.dumps(await repo.get("alerts/history", repo.world.maintainer))
    assert key not in seen
    assert "s3cr3t" not in seen
    async with services(app).sessionmaker() as db:
        row = (await db.execute(select(AlertChannel))).scalar_one()
        assert row.url_enc is not None
        assert row.signing_key_enc is not None
        assert b"s3cr3t" not in row.url_enc
        assert key.encode() not in row.signing_key_enc


async def test_a_host_that_is_away_is_tried_again_and_then_given_up(
    app: FastAPI, repo: Repo, outside: Outside
) -> None:
    await channel(repo, "webhook", url=SECRET_URL)
    await over_budget(repo)
    outside.status = 503
    waits = []
    for _ in range(TRIES):
        before = datetime.now(UTC)
        assert await send_due(services(app)) == 1
        (row,) = await rows(app)
        waits.append(round((row.next_try_at - before) / timedelta(seconds=1)))
        assert row.error == "It answered 503."
        assert await send_due(services(app)) == 0  # not before its time
        await later(app)
    assert waits[:-1] == [30, 120, 600, 3600, 14400]
    (row,) = await rows(app)
    assert (row.status, row.attempts) == (AlertDeliveryStatus.FAILED, TRIES)
    assert await send_due(services(app)) == 0
    assert len(outside.posts) == TRIES


async def test_one_try_is_enough_for_an_address_that_is_wrong(
    app: FastAPI, repo: Repo, outside: Outside
) -> None:
    await channel(repo, "slack", url=SECRET_URL)
    await over_budget(repo)
    outside.status = 404
    await send_due(services(app))
    (row,) = await rows(app)
    assert (row.status, row.error) == (AlertDeliveryStatus.FAILED, "It answered 404.")


async def test_a_name_that_moved_into_the_network_is_refused(
    app: FastAPI, repo: Repo, outside: Outside
) -> None:
    """The name was public when it was saved. It is looked up again for each message."""
    await channel(repo, "webhook", url=SECRET_URL)
    await over_budget(repo)
    outside.ip = "169.254.169.254"
    await send_due(services(app))
    (row,) = await rows(app)
    assert row.status is AlertDeliveryStatus.FAILED
    assert "private network" in (row.error or "")
    assert outside.posts == []


async def test_nobody_hears_that_it_is_over_who_never_heard_of_it(
    app: FastAPI, repo: Repo, outside: Outside
) -> None:
    await channel(repo, "slack", url=SECRET_URL)
    await over_budget(repo)
    await repo.commit(SMALL)  # over before the first message left
    assert await send_due(services(app)) == 0
    (row,) = await rows(app)
    assert row.status is AlertDeliveryStatus.DROPPED
    assert outside.posts == []


async def test_a_test_message_says_how_it_went(app: FastAPI, repo: Repo, outside: Outside) -> None:
    made = await channel(repo, "webhook", url=SECRET_URL)
    path = f"/api/v1/alert-channels/{made['channel']['id']}/test"
    good = await repo.send("POST", path, None, repo.world.maintainer)
    assert good.status_code == 200
    assert [d["status"] for d in good.json()] == ["sent"]
    assert json.loads(outside.posts[0].content)["type"] == "test"
    outside.down = True
    bad = (await repo.send("POST", path, None, repo.world.maintainer)).json()
    assert (bad[0]["status"], bad[0]["error"]) == ("failed", "It could not be reached.")
    assert await send_due(services(app)) == 0  # a test is not tried again
    codes = [
        (await repo.send("POST", path, None, repo.world.maintainer)).status_code for _ in range(9)
    ]
    assert codes[-1] == 429


async def test_the_address_is_never_in_the_log(app: FastAPI, repo: Repo, outside: Outside) -> None:
    out = io.StringIO()
    configure_logging(services(app).settings.model_copy(update={"log_level": "DEBUG"}), out)
    try:
        await channel(repo, "slack", url=SECRET_URL)
        await over_budget(repo)
        await send_due(services(app))
        outside.down = True
        await repo.commit(SMALL)
        await send_due(services(app))
    finally:
        configure_logging(services(app).settings)
    assert '"alert_delivery"' in out.getvalue()
    assert "s3cr3t" not in out.getvalue()


async def test_several_senders_share_the_work(app: FastAPI, repo: Repo, outside: Outside) -> None:
    for _ in range(4):
        await channel(repo, "slack", url=SECRET_URL)
    await over_budget(repo)
    counts = await asyncio.gather(*(send_due(services(app)) for _ in range(5)))
    assert sum(counts) == 4
    assert len(outside.posts) == 4


async def test_the_sender_goes_on_after_a_failure(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0

    async def broken(_services: object) -> int:
        nonlocal calls
        calls += 1
        raise RuntimeError("no database")

    monkeypatch.setattr("stackweight_server.alerts.send.send_due", broken)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(run_sender(services(app), 0.01), 0.3)
    assert calls > 2


async def test_the_guides_receiver_takes_what_is_sent(
    app: FastAPI, repo: Repo, outside: Outside
) -> None:
    """The Python in the guide on alerts works on a real message, and on no other."""
    guide = Path(__file__).parents[4] / "docs" / "getting-started" / "alerts.md"
    found = re.search(r"(?s)```python[^\n]*\n(.*?)```", guide.read_text(encoding="utf-8"))
    assert found is not None
    space: dict[str, Any] = {}
    exec(found[1], space)  # noqa: S102  # our own guide
    key = (await channel(repo, "webhook", url=SECRET_URL))["signing_key"]
    await over_budget(repo)
    await send_due(services(app))
    (post,) = outside.posts
    genuine = space["is_genuine"]
    headers = {k.title(): v for k, v in post.headers.items()}
    assert genuine(key, headers, post.content)
    assert not genuine(key, headers, post.content + b" ")
    assert not genuine(key + "x", headers, post.content)
    old = headers | {"X-Stackweight-Timestamp": "1700000000"}
    assert not genuine(key, old, post.content)


async def test_the_running_server_sends_by_itself(
    app: FastAPI, repo: Repo, outside: Outside, broker: StubBroker
) -> None:
    await channel(repo, "slack", url=SECRET_URL)
    await over_budget(repo)
    assert outside.posts == []  # this one does not look by itself
    settings = services(app).settings.model_copy(update={"alerts_poll_seconds": 1})
    transport = httpx.MockTransport(outside.handle)
    second = create_app(settings, broker=broker, http_transport=transport)
    async with second.router.lifespan_context(second):
        services(second).outbound.resolve = outside.resolve
        for _ in range(100):
            if (await rows(app))[0].status is AlertDeliveryStatus.SENT:
                break
            await asyncio.sleep(0.05)
    assert len(outside.posts) == 1
