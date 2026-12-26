"""What a group of resources is called: by an address in the data, in words for people."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

__all__ = ["base_of", "group_words"]

_INDEX: Final = re.compile(r"^(?P<base>.+)\[[^\[\]]+\]$")


def base_of(address: str) -> str:
    """Return an address without its index."""
    match = _INDEX.match(address)
    return match["base"] if match else address


def group_words(address: str, members: Sequence[str], name: str | None = None) -> str:
    """Return ``web and 2 like it`` for servers written one by one, else the name itself.

    Args:
        address: The address the group goes by.
        members: The resources in it; empty when it is one resource.
        name: What to call ``address``; itself when not given.
    """
    said = name or address
    if len({base_of(m) for m in members}) < 2:
        return said
    return f"{said} and {len(members) - 1} like it"
