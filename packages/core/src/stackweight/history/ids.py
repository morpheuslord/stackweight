"""The name of a recorded version: a hash of everything it holds.

A version is named the way a commit is: by its content, where it came from, who recorded it and
when. The same content recorded twice after different versions has two names, and nothing in a
version can change without changing its name.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Final

from stackweight.models.parsed_stack import ParsedStack

__all__ = ["SHORT_LENGTH", "content_id", "short_id", "stack_id"]

SHORT_LENGTH: Final = 7
"""Characters of an id that people see."""

_NOT_CONTENT: Final = frozenset(
    {"created_at", "tool_version", "schema_version", "inventory", "environments"}
)
"""When, with what and from how many files a stack was read, and what else it could have been read
with: not what it holds."""


def _digest(value: object) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _content(stack: ParsedStack) -> dict[str, Any]:
    data = stack.model_dump(mode="json", by_alias=True, exclude=set(_NOT_CONTENT))
    # The order parts were read in says nothing about the system.
    data["resources"].sort(key=lambda r: r["address"])
    data["edges"].sort(key=lambda e: (e["from"], e["to"], e["kind"], e["attribute"] or ""))
    for name in ("unknowns", "warnings"):
        data[name].sort(key=lambda item: json.dumps(item, sort_keys=True))
    return data


def stack_id(stack: ParsedStack) -> str:
    """Return the SHA-256 (hex) of what a stack holds, whatever read it and when."""
    return _digest(_content(stack))


def content_id(
    stack: ParsedStack,
    definitions_yaml: str | None,
    parents: Sequence[str],
    message: str,
    author: str,
    at: datetime,
) -> str:
    """Return the id of a version: a SHA-256 in hex.

    Args:
        stack: The assembled system.
        definitions_yaml: The load definition it is recorded with, as text.
        parents: The ids of the versions it follows, in order: none for the first one, two for
            a merge.
        message: What the author wrote.
        author: Who recorded it.
        at: When. A time without a zone is read as UTC.
    """
    moment = at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)
    return _digest(
        {
            "stack": stack_id(stack),
            "definitions": definitions_yaml,
            "parents": list(parents),
            "message": message,
            "author": author,
            "at": moment.isoformat(timespec="microseconds"),
        }
    )


def short_id(full: str) -> str:
    """Return the part of an id that people see."""
    return full[:SHORT_LENGTH]
