import json
import re
import uuid
from pathlib import Path

from fastapi import FastAPI
from httpx import AsyncClient
from typer.testing import CliRunner

from stackweight_server.cli import app as cli_app
from stackweight_server.openapi import EXPORT_PATH, PUBLIC_OPERATIONS, render_openapi

REPO_ROOT = Path(__file__).resolve().parents[3]
METHODS = ("get", "put", "post", "delete", "patch")


def _document() -> dict:  # type: ignore[type-arg]
    loaded: dict = json.loads(render_openapi())  # type: ignore[type-arg]
    return loaded


def test_committed_openapi_is_current() -> None:
    committed = (REPO_ROOT / EXPORT_PATH).read_text(encoding="utf-8")
    assert committed == render_openapi(), (
        "Run: uv run stackweight-server openapi export --out apps/web/lib/api/openapi.json"
    )


def test_every_route_has_problem_responses_documented() -> None:
    document = _document()
    assert "Problem" in document["components"]["schemas"]
    assert "HTTPValidationError" not in document["components"]["schemas"]
    for path, item in document["paths"].items():
        for method in METHODS:
            operation = item.get(method)
            if operation is None:
                continue
            responses = operation["responses"]
            where = f"{method.upper()} {path}"
            if (path, method) not in PUBLIC_OPERATIONS:
                assert {"401", "403"} <= set(responses), where
            if "{" in path:
                assert "404" in responses, where
            if operation.get("parameters") or operation.get("requestBody"):
                assert "422" in responses, where
            for status, response in responses.items():
                if status.startswith("4"):
                    assert "application/problem+json" in response.get("content", {}), where


async def test_operations_not_listed_public_refuse_anonymous_callers(client: AsyncClient) -> None:
    document = _document()
    for path, item in document["paths"].items():
        url = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)
        for method in METHODS:
            if method not in item or (path, method) in PUBLIC_OPERATIONS:
                continue
            response = await client.request(method.upper(), url)
            assert response.status_code == 401, f"{method.upper()} {path}"


def test_openapi_export_cli(tmp_path: Path) -> None:
    out = tmp_path / "openapi.json"
    runner = CliRunner()
    stale = runner.invoke(cli_app, ["openapi", "export", "--out", str(out), "--check"])
    assert stale.exit_code == 1
    written = runner.invoke(cli_app, ["openapi", "export", "--out", str(out)])
    assert written.exit_code == 0, written.output
    current = runner.invoke(cli_app, ["openapi", "export", "--out", str(out), "--check"])
    assert current.exit_code == 0
    printed = runner.invoke(cli_app, ["openapi", "export"])
    assert json.loads(printed.output)["info"]["title"] == "Stackweight"


def test_served_document_matches_export(app: FastAPI) -> None:
    assert app.openapi()["paths"].keys() == _document()["paths"].keys()
