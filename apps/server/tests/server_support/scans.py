"""Stacks, archives, agent keys and stored scans for scan and scenario tests."""

from __future__ import annotations

import gzip
import io
import uuid
import zipfile
from pathlib import Path

import dramatiq
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from server_support.actors import BASE_URL, services
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight_server.auth.agent_keys import AgentKeyService
from stackweight_server.db.models import Project, Scan, ScenarioRecord
from stackweight_server.db.models.enums import ScanSource
from stackweight_server.rbac.permissions import AgentKeyScope
from stackweight_server.repositories.scans import ScanRepository
from stackweight_server.services.ingest import accept_stack

MAIN_TF = """
provider "aws" {
  region = "us-east-1"
}

resource "aws_vpc" "main" {
  cidr_block = "10.0.0.0/16"
}

resource "aws_subnet" "a" {
  vpc_id     = aws_vpc.main.id
  cidr_block = "10.0.1.0/24"
}

resource "aws_security_group" "web" {
  vpc_id = aws_vpc.main.id
}

resource "aws_instance" "api" {
  ami                    = "ami-123"
  instance_type          = "t3.micro"
  subnet_id              = aws_subnet.a.id
  vpc_security_group_ids = [aws_security_group.web.id]
}
"""


def zip_bytes(files: dict[str, str]) -> bytes:
    """Return a zip archive holding ``files``."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def stack_zip() -> bytes:
    """A small Terraform stack as a zip archive."""
    return zip_bytes({"main.tf": MAIN_TF})


def parsed_stack(tmp: Path) -> ParsedStack:
    """Parse the small Terraform stack."""
    root = tmp / f"stack-{uuid.uuid4().hex}"
    root.mkdir(parents=True)
    (root / "main.tf").write_text(MAIN_TF)
    return parse_stack(root, ParseOptions())


def gzip_json(document: bytes) -> bytes:
    """Gzip a JSON document."""
    return gzip.compress(document)


async def agent_token(
    app: FastAPI,
    project: Project,
    scopes: tuple[AgentKeyScope, ...] = (AgentKeyScope.SCAN_SUBMIT,),
) -> str:
    """Create an agent key on ``project`` with ``scopes`` and return its plaintext."""
    async with services(app).sessionmaker() as db:
        token, _ = await AgentKeyService(db).generate(project, "ci", created_by=None, scopes=scopes)
        await db.commit()
    return token


def bearer(app: FastAPI, token: str) -> AsyncClient:
    """Return an HTTP client sending ``token`` as a bearer token."""
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url=BASE_URL,
        headers={"Authorization": f"Bearer {token}"},
    )


async def stored_scan(
    app: FastAPI, project: Project, stack: ParsedStack
) -> tuple[Scan, ScenarioRecord]:
    """Store ``stack`` as an agent scan on ``project``; return the scan and its baseline."""
    async with services(app).sessionmaker() as db:
        scan = await ScanRepository(db).add(project.id, ScanSource.AGENT)
        baseline = await accept_stack(db, scan, stack)
        await db.commit()
    return scan, baseline


def queued(app: FastAPI, queue: str = "default") -> list[tuple[str, tuple[object, ...]]]:
    """Return the actor name and arguments of each message waiting on a stub broker queue."""
    broker = services(app).jobs.broker
    pending = broker.queues[queue].queue  # type: ignore[attr-defined]
    messages = [dramatiq.Message.decode(raw) for raw in list(pending)]
    return [(m.actor_name, tuple(m.args)) for m in messages]
