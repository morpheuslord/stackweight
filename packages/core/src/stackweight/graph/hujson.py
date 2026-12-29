"""Read JSON with comments and commas after the last item, as Tailscale's policy file has."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from stackweight.characters import load_json

__all__ = ["read_hujson"]

_PIECE: Final = re.compile(
    r"(\"(?:[^\"\\]|\\.)*\")|//[^\n]*|/\*.*?\*/|,(?=(?:\s|//[^\n]*|/\*.*?\*/)*[}\]])", re.DOTALL
)


def read_hujson(text: object) -> Mapping[str, Any] | None:
    """Return the object a text holds, or ``None`` when it is not such a text."""
    if isinstance(text, Mapping):
        return text
    if not isinstance(text, str) or "{" not in text:
        return None
    try:
        found = load_json(_PIECE.sub(lambda m: m[1] or "", text))
    except (ValueError, RecursionError):
        return None
    return found if isinstance(found, Mapping) else None
