"""AI explanation settings and explanations, against a mocked provider only."""

import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from dramatiq.brokers.stub import StubBroker
from fastapi import FastAPI
from server_support.actors import client_for, make_actor, services
from server_support.scans import stored_scan
from server_support.world import build_project_world
from sqlalchemy import select

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight_server.db.models import AiSettingsRecord, AuditEvent
from stackweight_server.main import create_app
from stackweight_server.settings import Settings

KEY = "sk-live-very-secret-key-WXYZ"
DB_PASSWORD = "hunter2-must-never-leave"
SECRET_TF = f"""
provider "aws" {{
  region = "us-east-1"
}}

resource "aws_instance" "api" {{
  ami           = "ami-0secretimage"
  instance_type = "t3.micro"
  user_data     = "export TOKEN=abc-userdata-secret"
}}

resource "aws_db_instance" "main" {{
  engine         = "postgres"
  instance_class = "db.t3.micro"
  username       = "admin"
  password       = "{DB_PASSWORD}"
}}
"""


class FakeProvider:
    """Records requests and answers like the OpenAI and Anthropic APIs."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.reply = "The database is the largest cost."

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            if self.status != 200:
                return httpx.Response(self.status, json={"error": f"echo {KEY}"})
            if request.url.path.endswith("/models"):
                return httpx.Response(200, json={"data": [{"id": "model-b"}, {"id": "model-a"}]})
            if request.url.host == "api.anthropic.com":
                return httpx.Response(
                    200,
                    json={
                        "model": "claude-test",
                        "content": [{"type": "text", "text": self.reply}],
                        "usage": {"input_tokens": 321, "output_tokens": 12},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "model": "gpt-test",
                    "choices": [{"message": {"content": self.reply}}],
                    "usage": {"prompt_tokens": 321, "completion_tokens": 12},
                },
            )

        return httpx.MockTransport(handler)

    def bodies(self) -> list[str]:
        return [r.content.decode() for r in self.requests if r.method == "POST"]


@pytest.fixture
def provider() -> FakeProvider:
    return FakeProvider()


@pytest.fixture
def ai_overrides() -> dict[str, object]:
    return {}


@pytest.fixture
async def ai_app(
    settings: Settings, broker: StubBroker, provider: FakeProvider, ai_overrides: dict[str, object]
) -> AsyncIterator[FastAPI]:
    configured = Settings.model_validate({**settings.model_dump(), **ai_overrides})
    application = create_app(configured, broker=broker, http_transport=provider.transport())
    async with application.router.lifespan_context(application):
        yield application


async def _configure(app: FastAPI, **body: object) -> httpx.Response:
    root = await make_actor(app, f"root-{uuid.uuid4().hex[:6]}@example.com", is_superadmin=True)
    async with client_for(app, root) as http:
        return await http.put("/api/v1/admin/ai", json=body)


def _stack(tmp: Path):  # type: ignore[no-untyped-def]
    root = tmp / f"stack-{uuid.uuid4().hex}"
    root.mkdir(parents=True)
    (root / "main.tf").write_text(SECRET_TF)
    return parse_stack(root, ParseOptions())


async def test_settings_need_instance_administration(ai_app: FastAPI) -> None:
    world = await build_project_world(ai_app)
    for actor in (world.owner, world.member):
        async with client_for(ai_app, actor) as http:
            assert (await http.get("/api/v1/admin/ai")).status_code == 403
            assert (await http.put("/api/v1/admin/ai", json={"enabled": True})).status_code == 403
            assert (await http.post("/api/v1/admin/ai/test")).status_code == 403
            models = await http.post("/api/v1/admin/ai/models", json={"provider": "openai"})
            assert models.status_code == 403
    async with client_for(ai_app) as anonymous:
        assert (await anonymous.get("/api/v1/admin/ai")).status_code == 401


async def test_save_seals_the_key_and_never_returns_it(
    ai_app: FastAPI, provider: FakeProvider
) -> None:
    root = await make_actor(ai_app, "root@example.com", is_superadmin=True)
    async with client_for(ai_app, root) as http:
        empty = await http.get("/api/v1/admin/ai")
        saved = await http.put(
            "/api/v1/admin/ai",
            json={"enabled": True, "provider": "openai", "model": "gpt-test", "api_key": KEY},
        )
        again = await http.get("/api/v1/admin/ai")
        renamed = await http.put("/api/v1/admin/ai", json={"model": "gpt-other"})
    assert empty.json()["provider"] == "none" and empty.json()["source"] == "default"
    assert saved.status_code == 200, saved.text
    out = again.json()
    assert out["api_key_set"] is True and out["api_key_last4"] == "WXYZ"
    assert out["source"] == "saved" and out["egress_host"] == "api.openai.com"
    assert out["missing"] is None and out["enabled"] is True
    assert renamed.json()["model"] == "gpt-other" and renamed.json()["api_key_set"]
    for response in (saved, again, renamed):
        assert KEY not in response.text and "very-secret" not in response.text
    svc = services(ai_app)
    async with svc.sessionmaker() as db:
        row = (await db.execute(select(AiSettingsRecord))).scalar_one()
        events = (
            (await db.execute(select(AuditEvent).where(AuditEvent.action == "instance.ai.updated")))
            .scalars()
            .all()
        )
    assert row.api_key_enc is not None and KEY.encode() not in row.api_key_enc
    assert svc.secret_box.open(row.api_key_enc).decode() == KEY
    assert [e.data["changed"] for e in events] == [
        ["enabled", "provider", "model", "api_key"],
        ["model"],
    ]
    assert all(KEY not in json.dumps(e.data) for e in events)
    assert provider.requests == []


async def test_provider_change_drops_key_and_validates_url(ai_app: FastAPI) -> None:
    await _configure(ai_app, enabled=True, provider="openai", model="gpt-test", api_key=KEY)
    root = await make_actor(ai_app, "root2@example.com", is_superadmin=True)
    async with client_for(ai_app, root) as http:
        bad = await http.put("/api/v1/admin/ai", json={"provider": "ollama", "base_url": "ftp://x"})
        metadata = await http.put(
            "/api/v1/admin/ai", json={"provider": "ollama", "base_url": "http://169.254.169.254"}
        )
        ok = await http.put(
            "/api/v1/admin/ai",
            json={"provider": "ollama", "base_url": "http://ollama:11434/", "model": "llama3"},
        )
        hosted = await http.put(
            "/api/v1/admin/ai", json={"provider": "anthropic", "base_url": "http://evil.example"}
        )
        unknown = await http.put("/api/v1/admin/ai", json={"provider": "gemini"})
    assert bad.status_code == 422 and bad.json()["code"] == "invalid_base_url"
    assert metadata.status_code == 422
    assert ok.status_code == 200, ok.text
    assert ok.json()["base_url"] == "http://ollama:11434" and ok.json()["api_key_set"] is False
    assert ok.json()["missing"] is None and ok.json()["egress_host"] == "ollama"
    assert hosted.json()["base_url"] is None and hosted.json()["egress_host"] == "api.anthropic.com"
    assert hosted.json()["missing"] == "No model is chosen."
    assert unknown.status_code == 422


@pytest.mark.parametrize(
    "ai_overrides",
    [{"ai_provider": "anthropic", "ai_model": "claude-test", "ai_api_key": KEY}],
)
async def test_environment_seeds_and_test_prompt(ai_app: FastAPI, provider: FakeProvider) -> None:
    root = await make_actor(ai_app, "root@example.com", is_superadmin=True)
    async with client_for(ai_app, root) as http:
        seeded = await http.get("/api/v1/admin/ai")
        tested = await http.post("/api/v1/admin/ai/test")
        provider.status = 401
        refused = await http.post("/api/v1/admin/ai/test")
    assert seeded.json()["source"] == "environment" and seeded.json()["api_key_last4"] == "WXYZ"
    assert tested.status_code == 200, tested.text
    assert tested.json()["ok"] is True and tested.json()["reply"]
    assert provider.requests[0].headers["x-api-key"] == KEY
    assert "Stackweight can reach this model" in provider.bodies()[0]
    assert refused.json()["ok"] is False and "refused the API key" in refused.json()["error"]
    assert KEY not in refused.text
    async with services(ai_app).sessionmaker() as db:
        tests = (
            (await db.execute(select(AuditEvent).where(AuditEvent.action == "instance.ai.tested")))
            .scalars()
            .all()
        )
    assert sorted(e.data["ok"] for e in tests) == [False, True]


async def test_test_prompt_without_settings_says_why(ai_app: FastAPI) -> None:
    root = await make_actor(ai_app, "root@example.com", is_superadmin=True)
    async with client_for(ai_app, root) as http:
        tested = await http.post("/api/v1/admin/ai/test")
    assert tested.json()["ok"] is False and "No AI provider" in tested.json()["error"]


async def test_model_list(ai_app: FastAPI, provider: FakeProvider) -> None:
    root = await make_actor(ai_app, "root@example.com", is_superadmin=True)
    async with client_for(ai_app, root) as http:
        needs_key = await http.post("/api/v1/admin/ai/models", json={"provider": "openai"})
        listed = await http.post(
            "/api/v1/admin/ai/models", json={"provider": "openai", "api_key": KEY}
        )
        provider.status = 403
        refused = await http.post(
            "/api/v1/admin/ai/models", json={"provider": "openai", "api_key": KEY}
        )
    assert needs_key.status_code == 422
    assert listed.json() == {"models": ["model-a", "model-b"]}
    assert str(provider.requests[0].url) == "https://api.openai.com/v1/models"
    assert refused.status_code == 502 and KEY not in refused.text


async def _explain_world(app: FastAPI, tmp: Path, *, org_on: bool = True):  # type: ignore[no-untyped-def]
    world = await build_project_world(app, {"ai_explanations": True} if org_on else None)
    assert world.project is not None
    scan, _ = await stored_scan(app, world.project, _stack(tmp))
    return world, scan


async def test_explain_sends_only_computed_results(
    ai_app: FastAPI, provider: FakeProvider, tmp_path: Path
) -> None:
    await _configure(ai_app, enabled=True, provider="openai", model="gpt-test", api_key=KEY)
    world, scan = await _explain_world(ai_app, tmp_path)
    body = {"topic": "cost", "address": "aws_db_instance.main"}
    async with client_for(ai_app, world.viewer) as http:
        status = await http.get(f"/api/v1/scans/{scan.id}/ai-status")
        preview = await http.post(f"/api/v1/scans/{scan.id}/explain/preview", json=body)
        sent_before = len(provider.requests)
        answer = await http.post(f"/api/v1/scans/{scan.id}/explain", json=body)
    assert status.json()["available"] is True and status.json()["provider"] == "openai"
    assert status.json()["can_enable_org"] is False
    assert preview.status_code == 200, preview.text
    assert sent_before == 0
    assert answer.status_code == 200, answer.text
    out = answer.json()
    assert out["text"] == provider.reply and out["provider_label"] == "OpenAI"
    assert out["input_tokens"] == 321 and out["output_tokens"] == 12
    sent = json.loads(provider.bodies()[0])
    system, user = sent["messages"][0]["content"], sent["messages"][1]["content"]
    assert system == preview.json()["system"] and user == preview.json()["prompt"]
    assert "never give a new estimate" in system and "not in this scan's data" in system
    assert "aws_db_instance.main" in user and "instance_class=db.t3.micro" in user
    assert "instance_type=t3.micro" in user and "region=us-east-1" in user
    everything = json.dumps(sent)
    for leaked in (
        DB_PASSWORD,
        "ami-0secretimage",
        "userdata-secret",
        "main.tf",
        "viewer@example.com",
        "admin",
        KEY,
    ):
        assert leaked not in everything, leaked
    assert sent["max_completion_tokens"] == services(ai_app).settings.ai_max_output_tokens


async def test_question_and_topics(ai_app: FastAPI, provider: FakeProvider, tmp_path: Path) -> None:
    await _configure(ai_app, enabled=True, provider="anthropic", model="claude-test", api_key=KEY)
    world, scan = await _explain_world(ai_app, tmp_path)
    async with client_for(ai_app, world.member) as http:
        hidden = await http.post(f"/api/v1/scans/{scan.id}/explain", json={"topic": "load"})
    assert hidden.status_code == 404
    async with client_for(ai_app, world.viewer) as http:
        for topic in ("overview", "load", "bottlenecks", "division", "access", "resource"):
            r = await http.post(f"/api/v1/scans/{scan.id}/explain/preview", json={"topic": topic})
            assert r.status_code == 200, (topic, r.text)
        empty = await http.post(f"/api/v1/scans/{scan.id}/explain", json={"topic": "question"})
        missing = await http.post(
            f"/api/v1/scans/{scan.id}/explain/preview",
            json={"topic": "resource", "address": "aws_instance.gone"},
        )
        asked = await http.post(
            f"/api/v1/scans/{scan.id}/explain",
            json={"topic": "question", "question": "Why is the database unpriced?"},
        )
    assert empty.status_code == 422
    assert missing.status_code == 409
    assert asked.status_code == 200, asked.text
    sent = json.loads(provider.bodies()[-1])
    assert "Why is the database unpriced?" in sent["messages"][0]["content"]
    assert "No load results" in sent["messages"][0]["content"]


async def test_off_until_instance_and_org_turn_it_on(
    ai_app: FastAPI, provider: FakeProvider, tmp_path: Path
) -> None:
    world, scan = await _explain_world(ai_app, tmp_path, org_on=False)
    url = f"/api/v1/scans/{scan.id}"
    async with client_for(ai_app, world.viewer) as http:
        off = await http.get(f"{url}/ai-status")
        refused = await http.post(f"{url}/explain", json={"topic": "cost"})
    assert off.json()["reason"] == "instance_off" and off.json()["available"] is False
    assert "Admin settings" in off.json()["message"]
    assert refused.status_code == 409 and refused.json()["code"] == "ai_instance_off"
    await _configure(ai_app, enabled=True, provider="openai", model="gpt-test", api_key=KEY)
    async with client_for(ai_app, world.admin) as http:
        org_off = await http.get(f"{url}/ai-status")
        org_refused = await http.post(f"{url}/explain", json={"topic": "cost"})
    assert org_off.json()["reason"] == "org_off" and org_off.json()["can_enable_org"] is True
    assert org_refused.json()["code"] == "ai_org_off"
    async with client_for(ai_app, world.member) as http:
        member = await http.patch(
            f"/api/v1/orgs/{world.org.id}", json={"settings": {"ai_explanations": True}}
        )
    assert member.status_code == 403
    async with client_for(ai_app, world.admin) as http:
        turned = await http.patch(
            f"/api/v1/orgs/{world.org.id}", json={"settings": {"ai_explanations": True}}
        )
        on = await http.get(f"{url}/ai-status")
    assert turned.status_code == 200 and turned.json()["settings"]["ai_explanations"] is True
    assert on.json()["available"] is True
    await _configure(ai_app, enabled=False)
    async with client_for(ai_app, world.admin) as http:
        instance_off = await http.get(f"{url}/ai-status")
    assert instance_off.json()["reason"] == "instance_off"
    assert provider.requests == []


@pytest.mark.parametrize("ai_overrides", [{"ai_requests_per_hour": 1}])
async def test_rate_limit_and_provider_errors(
    ai_app: FastAPI, provider: FakeProvider, tmp_path: Path
) -> None:
    await _configure(ai_app, enabled=True, provider="openai", model="gpt-test", api_key=KEY)
    world, scan = await _explain_world(ai_app, tmp_path)
    provider.status = 429
    async with client_for(ai_app, world.viewer) as http:
        failed = await http.post(f"/api/v1/scans/{scan.id}/explain", json={"topic": "cost"})
        limited = await http.post(f"/api/v1/scans/{scan.id}/explain", json={"topic": "cost"})
    assert failed.status_code == 502 and "rate limiting" in failed.json()["detail"]
    assert KEY not in failed.text
    assert limited.status_code == 429 and "Retry-After" in limited.headers
