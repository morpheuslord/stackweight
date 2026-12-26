"""Pushing versions, running the jobs that follow and made-up prices, for history tests.

The prices are made up for tests and are not real provider prices.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import dramatiq
from fastapi import FastAPI
from httpx import AsyncClient, Response

from server_support.actors import Actor, client_for, services
from server_support.scans import agent_token, bearer, gzip_json
from server_support.world import ProjectWorld
from stackweight.history.system import Part, SystemSettings, assemble
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.fetchers.base import PriceRow
from stackweight_server.alerts.watch import look_at_all
from stackweight_server.db.models import Project
from stackweight_server.jobs.change_job import run_change, run_compare_scan
from stackweight_server.jobs.evaluate_job import run_evaluate
from stackweight_server.jobs.history_job import run_refresh_history, run_refresh_project
from stackweight_server.jobs.parse_job import run_parse
from stackweight_server.jobs.reprice_job import run_reprice
from stackweight_server.jobs.runtime import JobRuntime
from stackweight_server.pricing.pg_source import PgPriceSource
from stackweight_server.pricing.snapshot_service import SnapshotService
from stackweight_server.rbac.permissions import AgentKeyScope

HOURLY = {"t3.micro": "0.01", "t3.small": "0.02", "t3.medium": "0.04"}
"""Made-up prices an hour."""
CPUS = {"t3.medium": "4"}
"""How many processors, where it is not two."""

LOAD = """\
version: 1
drivers:
  users: {kind: count, value: 100}
  calls_per_user: {kind: rate, value: 1, per: users, every: second}
actions:
  call_api:
    rate: "drivers.calls_per_user * drivers.users"
    ops: {api_request: 1, cpu_ms: 5}
relations:
  - op: api_request
    to: "aws_instance.api"
  - op: cpu_ms
    to: "aws_instance.api"
"""
BUSIER = LOAD.replace("value: 100", "value: 400")


def server(name: str = "api", size: str = "t3.micro") -> str:
    """Return a Terraform server."""
    return f'resource "aws_instance" "{name}" {{\n  ami = "ami-1"\n  instance_type = "{size}"\n}}\n'


def code(*blocks: str) -> str:
    """Return a Terraform file with the test region."""
    return "\n".join(['provider "aws" {\n  region = "us-east-1"\n}', *blocks])


def read(tmp: Path, text: str) -> ParsedStack:
    """Parse one Terraform file."""
    root = tmp / uuid.uuid4().hex
    root.mkdir(parents=True)
    (root / "main.tf").write_text(text)
    return parse_stack(root, ParseOptions())


def system(tmp: Path, parts: Mapping[str, str], **settings: Any) -> ParsedStack:
    """Parse one Terraform file per deployment and put them together."""
    read_parts = [Part(name, name, read(tmp, text)) for name, text in parts.items()]
    return assemble(read_parts, SystemSettings(**settings), lambda: datetime.now(UTC))


def price_rows(hourly: Mapping[str, str]) -> Iterator[PriceRow]:
    """Yield the price list for these prices an hour."""
    for name, price in hourly.items():
        yield PriceRow(
            provider="aws",
            service="AmazonEC2",
            sku=f"SKU-{name}",
            region="us-east-1",
            unit="Hrs",
            usd_per_unit=Decimal(price),
            term="on_demand",
            attributes={
                "productFamily": "Compute Instance",
                "instanceType": name,
                "operatingSystem": "Linux",
                "tenancy": "Shared",
                "preInstalledSw": "NA",
                "capacitystatus": "Used",
                "licenseModel": "No License required",
                "vcpu": CPUS.get(name, "2"),
                "memory": "4 GiB",
            },
            effective_from=date(2026, 12, 1),
        )


class _Prices:
    provider = "aws"

    def __init__(self, hourly: Mapping[str, str]) -> None:
        self.hourly = hourly

    def fetch(self, services: set[str], regions: set[str] | None) -> Iterator[PriceRow]:
        yield from price_rows(self.hourly)


def set_prices(app: FastAPI, hourly: Mapping[str, str] = HOURLY) -> None:
    """Make a price list the active one, as a price pull does."""
    settings = services(app).settings
    SnapshotService(settings.database_url_sync).refresh(
        "aws", _Prices(hourly), services={"AmazonEC2"}, force=True
    )
    prices = services(app).evaluator._prices  # type: ignore[attr-defined]
    assert isinstance(prices, PgPriceSource)
    prices.clear_cache()


async def run_jobs(app: FastAPI) -> list[str]:
    """Run every queued job, and those that they queue, as the worker would."""
    rt = JobRuntime.from_services(services(app))
    waiting = services(app).jobs.broker.queues["default"]  # type: ignore[attr-defined]
    done: list[str] = []
    while not waiting.empty():
        message = dramatiq.Message.decode(waiting.get_nowait())
        waiting.task_done()
        name, args = message.actor_name, message.args
        done.append(name)
        if name == "parse_upload":
            await run_parse(rt, uuid.UUID(args[0]))
        elif name == "evaluate_scenario":
            await run_evaluate(rt, uuid.UUID(args[0]), with_sweep=bool(args[1]))
        elif name == "compare_scan":
            await run_compare_scan(rt, uuid.UUID(args[0]))
        elif name == "compute_change":
            await run_change(rt, uuid.UUID(args[0]))
        elif name == "refresh_project":
            await run_refresh_project(rt, uuid.UUID(args[0]))
        elif name == "refresh_history":
            await run_refresh_history(rt)
        elif name == "check_alerts":
            await look_at_all(rt.sessionmaker)
        elif name == "reprice_baselines":
            await run_reprice(rt, str(args[0]))
        else:
            raise AssertionError(f"no job {name}")
    return done


@dataclass
class Repo:
    """A project as somebody pushing to it sees it."""

    app: FastAPI
    world: ProjectWorld
    tmp: Path
    token: str
    numbers: dict[int, dict[str, Any]] = field(default_factory=dict)

    @property
    def project(self) -> Project:
        """The project."""
        assert self.world.project is not None
        return self.world.project

    def url(self, path: str) -> str:
        """Return the address of something in the project."""
        return f"/api/v1/projects/{self.project.id}/{path}"

    def folders(self, **folders: str) -> ParsedStack:
        """Parse a repository with one Terraform file in each folder, as an upload is."""
        root = self.tmp / uuid.uuid4().hex
        for name, text in folders.items():
            (root / name).mkdir(parents=True)
            (root / name / "main.tf").write_text(text)
        return parse_stack(root, ParseOptions())

    def agent(self) -> AsyncClient:
        """Return a client that sends the project's key."""
        return bearer(self.app, self.token)

    async def push(
        self, stack: ParsedStack | str, *, token: str | None = None, **fields: Any
    ) -> Response:
        """Push a version in format 2."""
        if isinstance(stack, str):
            stack = read(self.tmp, stack)
        body = {"format": 2, "stack": stack.model_dump(mode="json"), **fields}
        async with bearer(self.app, token or self.token) as http:
            return await http.post(
                self.url("scans/agent"), content=gzip_json(json.dumps(body).encode())
            )

    async def commit(
        self, stack: ParsedStack | str, *, run: bool = True, **fields: Any
    ) -> dict[str, Any]:
        """Push a version that has to be accepted and run what follows."""
        response = await self.push(stack, **fields)
        assert response.status_code == 202, response.text
        body: dict[str, Any] = response.json()
        self.numbers[body["number"]] = body
        if run:
            await run_jobs(self.app)
        return body

    async def get(self, path: str, actor: Actor | None = None) -> Any:
        """Read something as the viewer; it has to be there."""
        async with client_for(self.app, actor or self.world.viewer) as http:
            response = await http.get(self.url(path) if not path.startswith("/") else path)
        assert response.status_code == 200, response.text
        return response.json()

    async def send(
        self,
        method: str,
        path: str,
        body: object = None,
        actor: Actor | None = None,
        **kwargs: Any,
    ) -> Response:
        """Send a request as the editor."""
        async with client_for(self.app, actor or self.world.editor) as http:
            url = self.url(path) if not path.startswith("/") else path
            return await http.request(method, url, json=body, **kwargs)

    async def main_id(self) -> str:
        """Return the id of ``main``."""
        found = await self.get("branches")
        return str(next(b["id"] for b in found if b["name"] == "main"))


async def make_repo(app: FastAPI, world: ProjectWorld, tmp: Path) -> Repo:
    """Return the project with a key that may push and change the history."""
    assert world.project is not None
    scopes = (AgentKeyScope.SCAN_SUBMIT, AgentKeyScope.RESULTS_READ, AgentKeyScope.HISTORY_WRITE)
    return Repo(app, world, tmp, await agent_token(app, world.project, scopes))
