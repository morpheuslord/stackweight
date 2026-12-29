"""Read from a Terraform state which running resource each address of the code is.

A state holds every setting of every resource, passwords among them. Only identifiers are taken
from it, in memory: nothing of it is written down or sent anywhere.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from stackweight.errors import StackweightError
from stackweight.security.kinds import kinds, kinds_of_type
from stackweight.security.model import LiveCloud

__all__ = ["StateError", "read_state", "with_state"]

_IDS: Final = ("arn", "id", "self_link")
_MAX_BYTES: Final = 500_000_000


class StateError(StackweightError):
    """The Terraform state cannot be read."""


def read_state(path: Path) -> dict[str, list[str]]:
    """Return the identifiers of every resource in a state, by its address.

    Args:
        path: A state file, or what ``terraform state pull`` prints.

    Raises:
        StateError: The file is too large, is no JSON, or is no state.
    """
    try:
        if path.stat().st_size > _MAX_BYTES:
            msg = f"{path} is larger than {_MAX_BYTES // 1_000_000} MB"
            raise StateError(msg)
        found = json.loads(path.read_bytes())
    except (OSError, ValueError, RecursionError):
        msg = f"{path} can't be read as a Terraform state"
        raise StateError(msg) from None
    rows = found.get("resources") if isinstance(found, dict) else None
    if not isinstance(rows, list):
        msg = f"{path} is not a Terraform state of version 4 (Terraform 0.12 or newer, or OpenTofu)"
        raise StateError(msg)
    out: dict[str, list[str]] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("mode") != "managed":
            continue
        base = ".".join(
            str(row[k]) for k in ("module", "type", "name") if isinstance(row.get(k), str)
        )
        for one in row.get("instances") or []:
            if isinstance(one, dict):
                ids = _ids(one.get("attributes"))
                if ids:
                    out[base + _index(one.get("index_key"))] = ids
    return out


def with_state(live: LiveCloud, state: Mapping[str, list[str]]) -> LiveCloud:
    """Return the running cloud with the address of each resource that the state names."""
    known: dict[tuple[str, str], list[str]] = {}
    for item in live.resources:
        for name in dict.fromkeys((item.id, item.id.replace(":", "/").rpartition("/")[2])):
            for type_ in kinds()[item.kind].types if item.kind in kinds() else ():
                known.setdefault((type_, name), []).append(item.id)
    found: dict[str, str] = {}
    for address, identifiers in state.items():
        type_ = _type(address)
        for identifier in identifiers if type_ in kinds_of_type() else ():
            ids = known.get((type_, identifier), [])
            if len(ids) == 1:
                found[address] = ids[0]
                break
    return live.model_copy(update={"addresses": found})


def _type(address: str) -> str:
    """Return the type in an address, which may have modules before it and an index after."""
    plain = re.sub(r"\[[^\]]*\]", "", address).split(".")
    return plain[-2] if len(plain) > 1 else ""


def _ids(attributes: Any) -> list[str]:  # noqa: ANN401
    held = attributes if isinstance(attributes, Mapping) else {}
    return [v for v in (held.get(k) for k in _IDS) if isinstance(v, str) and v]


def _index(key: object) -> str:
    if key is None:
        return ""
    return f"[{json.dumps(key)}]" if isinstance(key, str) else f"[{key}]"
