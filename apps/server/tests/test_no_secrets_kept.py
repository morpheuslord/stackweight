"""Nothing the server stores, prints or logs holds a secret from a stack or its own settings."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from pydantic import ValidationError
from server_support.actors import services
from server_support.scans import agent_token, bearer, gzip_json, parsed_stack, zip_bytes
from server_support.world import build_project_world
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from stackweight.models.values import AttrValue, Source
from stackweight_server.db.models import ParsedStackRecord
from stackweight_server.db.models.enums import ScanSource
from stackweight_server.jobs.parse_job import run_parse
from stackweight_server.jobs.runtime import JobRuntime, upload_path
from stackweight_server.repositories.scans import ScanRepository
from stackweight_server.settings import Settings

FAKE = "Fixture" + "Word7x9Q"

STACK = f"""
provider "aws" {{ region = "us-east-1" }}
variable "login" {{
  sensitive = true
  default   = "{FAKE}1"
}}
resource "aws_instance" "api" {{
  instance_type = "t3.micro"
  user_data     = "#!/bin/sh\\necho {FAKE}2"
}}
resource "aws_lambda_function" "f" {{
  function_name = "f"
  environment {{ variables = {{ WORD = var.login, API_TOKEN = "{FAKE}3" }} }}
}}
"""


async def _stored(app: FastAPI) -> str:
    async with services(app).sessionmaker() as db:
        record = (await db.execute(select(ParsedStackRecord))).scalar_one()
        return json.dumps(record.document)


async def test_an_upload_is_stored_without_its_secrets(app: FastAPI) -> None:
    world = await build_project_world(app)
    svc = services(app)
    async with svc.sessionmaker() as db:
        scan = await ScanRepository(db).add(world.project.id, ScanSource.UPLOAD)  # type: ignore[union-attr]
        await db.commit()
    path = upload_path(svc.settings, scan.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(zip_bytes({"main.tf": STACK}))
    await run_parse(JobRuntime.from_services(svc), scan.id)
    stored = await _stored(app)
    assert "aws_lambda_function.f" in stored and "***" in stored
    assert FAKE not in stored


async def test_what_an_older_agent_sends_is_stored_without_its_secrets(
    app: FastAPI, tmp_path: Path
) -> None:
    world = await build_project_world(app)
    token = await agent_token(app, world.project)  # type: ignore[arg-type]
    stack = parsed_stack(tmp_path)
    api = stack.resource("aws_instance.api")
    api.attributes["user_data"] = AttrValue(value=f"#!/bin/sh\necho {FAKE}", source=Source.CODE)
    api.attributes["admin_password"] = AttrValue(value=FAKE, source=Source.VARIABLE)
    body = stack.to_canonical_json()
    assert FAKE.encode() in body
    async with bearer(app, token) as http:
        response = await http.post(
            f"/api/v1/projects/{world.project.id}/scans/agent",  # type: ignore[union-attr]
            content=gzip_json(body),
        )
    assert response.status_code == 202, response.text
    stored = await _stored(app)
    assert "admin_password" in stored
    assert FAKE not in stored


async def test_a_failed_statement_does_not_quote_its_values(app: FastAPI) -> None:
    async with services(app).sessionmaker() as db:
        with pytest.raises(DBAPIError) as caught:
            await db.execute(text("SELECT * FROM no_such_table WHERE a = :a"), {"a": FAKE})
    assert FAKE not in str(caught.value)


ENV = {
    "DATABASE_URL": f"postgresql://sw:{FAKE}1@db:5432/sw",
    "REDIS_URL": f"redis://:{FAKE}2@redis:6379/0",
    "PUBLIC_BASE_URL": "https://sw.example",
    "SECRET_KEY_ENCRYPTION": Fernet.generate_key().decode(),
    "OIDC_ISSUER": "https://id.example",
    "OIDC_CLIENT_ID": "client-0123",
    "OIDC_CLIENT_SECRET": f"{FAKE}3",
    "RESEND_API_KEY": f"{FAKE}4",
    "AI_API_KEY": f"{FAKE}5",
}


def _quoted(output: str) -> set[str]:
    """Return the settings a text quotes, in whole or by their first letters."""
    secret = (*ENV.values(), "input_value")
    return {v for v in secret if v in output} | ({FAKE} if FAKE[:9] in output else set())


def test_a_settings_error_quotes_no_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("MAIL_PROVIDER", "gmail")
    with pytest.raises(ValidationError, match="needs SMTP_USERNAME") as caught:
        Settings()  # type: ignore[call-arg]
    assert not _quoted(str(caught.value) + repr(caught.value))


def test_printed_settings_show_no_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    settings = Settings()  # type: ignore[call-arg]
    shown = repr(settings) + str(settings)
    assert FAKE not in shown and ENV["SECRET_KEY_ENCRYPTION"] not in shown


@pytest.mark.parametrize(
    "command",
    [
        ["-c", "from stackweight_server.cli import app; app(['migrate'])"],
        ["-c", "import stackweight_server.jobs.worker"],
        ["-c", "from stackweight_server.main import create_app; create_app()"],
    ],
)
def test_a_start_with_wrong_settings_prints_no_secret(command: list[str]) -> None:
    result = subprocess.run(  # our own interpreter and code
        [sys.executable, *command],
        env={**ENV, "MAIL_PROVIDER": "gmail", "COLUMNS": "400", "PATH": ""},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    output = result.stdout + result.stderr
    assert "MAIL_PROVIDER=gmail needs" in output
    assert not _quoted(output)
