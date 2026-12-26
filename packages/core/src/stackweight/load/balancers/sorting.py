"""Putting what is registered together into places whose instances take turns."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from stackweight.load.balancers.naming import Names
from stackweight.timeline.names import base_of

__all__ = ["alike"]

_SINGLE: Final = re.compile(
    r"^(aws_instance|google_compute_instance|azurerm_(linux_|windows_)?virtual_machine)$"
)
_SIZES: Final = ("instance_type", "machine_type", "size", "vm_size")


def alike(names: Names, addresses: Iterable[str]) -> list[tuple[str, ...]]:
    """Return addresses in groups that work as one: servers of one size, or one resource each."""
    groups: dict[tuple[str, str], list[str]] = {}
    for address in dict.fromkeys(addresses):
        kind = names.type_of(address)
        size = next((names.text(address, s) for s in _SIZES if names.text(address, s)), "")
        key = (kind, size or base_of(address)) if _SINGLE.match(kind) else ("", base_of(address))
        groups.setdefault(key, []).append(address)
    return [tuple(sorted(found)) for found in groups.values()]
