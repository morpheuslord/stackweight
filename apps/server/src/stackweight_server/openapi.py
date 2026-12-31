"""The OpenAPI document: problem responses on every operation, and the checked-in export.

FastAPI describes request validation errors with its own schema; this server answers every
error as RFC 9457 problem details instead. :func:`install_openapi` rewrites the generated
document so each operation lists the problem responses it can return: 401 and 403 when it
needs credentials, 404 when its path names an object, 422 when it reads parameters or
a body. Operations that answer without credentials are listed in
:data:`PUBLIC_OPERATIONS`; a test checks every other one answers 401 to an anonymous caller.

The document is exported to ``apps/web/lib/api/openapi.json``; a test and the CI job
``api-contract`` fail when the checked-in file is not current.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Final

from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

from stackweight_server.problems import PROBLEM_MEDIA_TYPE
from stackweight_server.settings import Settings

EXPORT_PATH: Final = Path("apps/web/lib/api/openapi.json")
"""Where the document is checked in, relative to the repository root."""

PROBLEM_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "description": "An error, as RFC 9457 problem details.",
    "required": ["type", "title", "status"],
    "properties": {
        "type": {"type": "string"},
        "title": {"type": "string"},
        "status": {"type": "integer"},
        "detail": {"type": "string"},
        "instance": {"type": "string"},
        "code": {"type": "string"},
        "errors": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "loc": {"type": "array", "items": {"type": "string"}},
                    "msg": {"type": "string"},
                },
            },
        },
    },
    "additionalProperties": True,
}
_DESCRIPTIONS: Final = {
    "401": "Not signed in, or the credentials are not valid",
    "403": "Signed in, but not allowed to do this",
    "404": "The object does not exist or you cannot see it",
    "422": "The request is not valid",
}
PUBLIC_OPERATIONS: Final = frozenset(
    {
        ("/healthz", "get"),
        ("/readyz", "get"),
        ("/api/v1/auth/login", "post"),
        ("/api/v1/auth/config", "get"),
        ("/api/v1/auth/password-reset/request", "post"),
        ("/api/v1/auth/password-reset/check", "post"),
        ("/api/v1/auth/password-reset/confirm", "post"),
        ("/api/v1/auth/mfa/totp/verify", "post"),
        ("/api/v1/auth/oidc/login", "get"),
        ("/api/v1/auth/oidc/callback", "get"),
        ("/api/v1/auth/device", "post"),
        ("/api/v1/auth/device/token", "post"),
        ("/api/v1/invites/{token}/accept", "post"),
        ("/api/v1/cloud-identity/.well-known/openid-configuration", "get"),
        ("/api/v1/cloud-identity/keys", "get"),
    }
)
"""Operations that answer without credentials. Every other one documents 401 and 403."""
_SCHEMA_NAMES: Final = {
    "stackweight__access__model__Finding": "Finding",
    "stackweight__timeline__result__Finding": "LoadFinding",
}
"""Plain names for models of two core modules that share a class name."""
_METHODS: Final = ("get", "put", "post", "delete", "options", "head", "patch", "trace")


def _problem(status: str, description: str | None = None) -> dict[str, Any]:
    return {
        "description": description or _DESCRIPTIONS.get(status, "Error"),
        "content": {PROBLEM_MEDIA_TYPE: {"schema": {"$ref": "#/components/schemas/Problem"}}},
    }


def add_problem_responses(document: dict[str, Any]) -> dict[str, Any]:
    """Add the problem responses of each operation to a generated document, in place."""
    schemas = document.setdefault("components", {}).setdefault("schemas", {})
    schemas["Problem"] = PROBLEM_SCHEMA
    for name in ("HTTPValidationError", "ValidationError"):
        schemas.pop(name, None)
    for path, item in document.get("paths", {}).items():
        for method in _METHODS:
            operation = item.get(method)
            if operation is None:
                continue
            responses: dict[str, Any] = operation.setdefault("responses", {})
            wanted = []
            if (path, method) not in PUBLIC_OPERATIONS:
                wanted += ["401", "403"]
            if "{" in path:
                wanted.append("404")
            if operation.get("parameters") or operation.get("requestBody"):
                wanted.append("422")
            for status in wanted:
                responses[status] = _problem(status)
            for status, response in list(responses.items()):
                if status[:1] in ("4", "5") and status not in wanted:
                    responses[status] = _problem(status, response.get("description"))
    return document


def _plain_names(document: dict[str, Any]) -> dict[str, Any]:
    """Give models that share a class name the names of :data:`_SCHEMA_NAMES`."""

    def renamed(value: Any) -> Any:  # noqa: ANN401  # any JSON value
        if isinstance(value, dict):
            return {
                k: _ref(v) if k == "$ref" and isinstance(v, str) else renamed(v)
                for k, v in value.items()
            }
        return [renamed(v) for v in value] if isinstance(value, list) else value

    def _ref(target: str) -> str:
        prefix, _, name = target.rpartition("/")
        return f"{prefix}/{_SCHEMA_NAMES.get(name, name)}"

    out: dict[str, Any] = renamed(document)
    schemas = out["components"]["schemas"]
    out["components"]["schemas"] = dict(
        sorted((_SCHEMA_NAMES.get(n, n), s) for n, s in schemas.items())
    )
    return out


def install_openapi(app: FastAPI) -> None:
    """Make ``app.openapi()`` return the document with problem responses added."""

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            document = get_openapi(
                title=app.title,
                version=app.version,
                openapi_version=app.openapi_version,
                description=app.description,
                routes=app.routes,
            )
            app.openapi_schema = add_problem_responses(_plain_names(document))
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]


def export_settings() -> Settings:
    """Settings for building the app only to read its document; nothing connects."""
    return Settings(
        database_url="postgresql://export:export@localhost:5432/export",  # type: ignore[arg-type]
        redis_url="redis://localhost:6379/0",  # type: ignore[arg-type]
        secret_key_encryption=Fernet.generate_key().decode(),  # type: ignore[arg-type]
        public_base_url="https://stackweight.invalid",  # type: ignore[arg-type]
        migrate_on_start=False,
        log_level="WARNING",
        _env_file=None,
    )


def render_openapi() -> str:
    """Return the OpenAPI document as the JSON text that is checked in."""
    from stackweight_server.main import create_app

    document = create_app(export_settings()).openapi()
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"
