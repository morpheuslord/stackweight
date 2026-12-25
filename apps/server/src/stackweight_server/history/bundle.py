"""A push from the agent: every deployment of a system as one scan, or nothing.

Format 2 is one JSON object. Its ``stack`` is the whole system, put together on the machine
that read it, so there is nothing to join here and nothing that could arrive in part. A plain
``ParsedStack``, as older agents send it, is a push with only a stack.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from stackweight.models.parsed_stack import SCHEMA_VERSIONS, ParsedStack
from stackweight_server.problems import UnprocessableProblem

MAX_VALIDATION_ERRORS: Final = 50
MAX_FILES: Final = 5000


class Bundle(BaseModel):
    """What one push carries.

    Attributes:
        format: Always 2.
        parent: The scan the pusher last saw on the branch, by short id. When it is not the
            newest any more, the push is refused. ``None`` for a first scan, or from a tool
            that does not keep track.
        branch: The branch it goes on.
        new_history: Start a history of its own on a new branch.
        message: What changed.
        load_yaml: The load definition, when the pusher keeps one in the repository.
        stack: The system.
        files: The code, by path; only for a project that accepts it.
    """

    model_config = ConfigDict(extra="forbid")

    format: Literal[2] = 2
    parent: Annotated[str | None, Field(max_length=100)] = None
    branch: Annotated[str, Field(min_length=1, max_length=100)] = "main"
    new_history: bool = False
    message: Annotated[str, Field(max_length=500)] = ""
    load_yaml: str | None = None
    stack: ParsedStack
    files: Annotated[dict[str, str] | None, Field(max_length=MAX_FILES)] = None

    @model_validator(mode="after")
    def _new_history_has_no_parent(self) -> Bundle:
        if self.new_history and self.parent is not None:
            msg = "a new history has no parent"
            raise ValueError(msg)
        return self


def _problem(errors: list[Any], cause: ValidationError) -> UnprocessableProblem:
    if any(e["type"] == "json_invalid" for e in errors):
        return UnprocessableProblem(
            "The payload is not valid JSON.", extra={"code": "invalid_json"}
        )
    if any(tuple(e["loc"])[-1:] == ("schema_version",) for e in errors):
        return UnprocessableProblem(
            "The schema version is missing or not supported; send 1.0 or 1.1.",
            extra={"code": "unsupported_schema_version", "supported": list(SCHEMA_VERSIONS)},
        )
    # Only where and what: the rejected input may be code and is never repeated.
    shown = [
        {"loc": [str(p) for p in e["loc"]], "msg": e["msg"]}
        for e in cause.errors(include_input=False, include_url=False)[:MAX_VALIDATION_ERRORS]
    ]
    return UnprocessableProblem(
        "The payload does not match the ParsedStack schema.",
        extra={"code": "schema_violation", "errors": shown},
    )


_FIRST_KEY: Final = re.compile(rb'\s*\{\s*"([a-z_]{1,20})"')


def _is_bundle(raw: bytes) -> bool:
    """Whether the payload is a bundle, told from its first key.

    A ``ParsedStack`` shares no key with a bundle, and JSON objects have no order, so any key
    tells them apart. The whole document is only parsed once, by the validator.
    """
    first = _FIRST_KEY.match(raw)
    return first is not None and first.group(1).decode() in Bundle.model_fields


def read_bundle(raw: bytes) -> Bundle:
    """Validate a decompressed push.

    The bytes go straight to the schema validator, which also parses the JSON, so the
    document is never built twice and deep nesting is refused instead of overflowing.

    Raises:
        UnprocessableProblem: It is not JSON, its schema version is not supported or it does
            not match the schema.
    """
    try:
        if _is_bundle(raw):
            return Bundle.model_validate_json(raw)
        return Bundle(stack=ParsedStack.model_validate_json(raw))
    except ValidationError as exc:
        raise _problem(list(exc.errors(include_input=False, include_url=False)), exc) from exc
