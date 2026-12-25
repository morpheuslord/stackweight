"""Small helpers over an object's plain data."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from stackweight.yamlsafe import MarkedDict

__all__ = ["PatchError", "child", "copied", "each_text"]


class PatchError(Exception):
    """A patch or replacement that does not fit the object; the message says why."""


def copied(value: Any) -> Any:  # noqa: ANN401
    """Return a deep copy of plain data; line marks of mappings are kept."""
    if isinstance(value, dict):
        out = {key: copied(item) for key, item in value.items()}
        if not isinstance(value, MarkedDict):
            return out
        marked = MarkedDict(out)
        marked.line = value.line
        return marked
    if isinstance(value, list):
        return [copied(item) for item in value]
    return value


def child(data: dict[str, Any], key: str) -> dict[str, Any]:
    """Return the mapping under ``key``, made when it is missing or something else."""
    found = data.get(key)
    if not isinstance(found, dict):
        found = {}
        data[key] = found
    return found


def each_text(value: Any, change: Callable[[str], object]) -> Any:  # noqa: ANN401
    """Return ``value`` with every text in it changed."""
    if isinstance(value, str):
        return change(value)
    if isinstance(value, dict):
        return {k: each_text(v, change) for k, v in value.items()}
    if isinstance(value, list):
        return [each_text(v, change) for v in value]
    return value
