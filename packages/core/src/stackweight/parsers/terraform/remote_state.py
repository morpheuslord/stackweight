"""Where a Terraform root keeps its state, and which other states it reads.

One root's outputs reach another root through its state, so naming both places the same way
joins the two. Only names are kept (a bucket and a key, a workspace, a path): never an access
key, a password or an address with a user in it.
"""

from __future__ import annotations

import os
import posixpath
import re
from collections.abc import Mapping, Sequence
from typing import Final

from stackweight.models.parsed_stack import StackOutput, StateStore
from stackweight.models.values import JSONValue
from stackweight.parsers.terraform.hclvalues import HclValue, to_json_value
from stackweight.parsers.terraform.loader import LABELS_KEY

__all__ = ["REMOTE_STATE", "own_store", "read_store", "stack_outputs", "state_store"]

REMOTE_STATE: Final = "terraform_remote_state"
"""The data source that reads another root's outputs."""

_NAMES: Final[Mapping[str, tuple[str, ...]]] = {
    "s3": ("bucket", "key"),
    "gcs": ("bucket", "prefix"),
    "azurerm": ("storage_account_name", "container_name", "key"),
    "oss": ("bucket", "prefix", "key"),
    "cos": ("bucket", "prefix", "key"),
    "consul": ("path",),
    "kubernetes": ("namespace", "secret_suffix"),
    "pg": ("schema_name",),
}
"""The settings that say where a state is, by backend."""
_STATE_FILE: Final = "terraform.tfstate"


def _text(value: JSONValue) -> str | None:
    return value if isinstance(value, str) and value and "${" not in value else None


def state_store(
    backend: str, config: Mapping[str, JSONValue], folder: str, workspace: str = "default"
) -> str | None:
    """Return the place a state is kept as text, or ``None`` when the code leaves it open.

    Args:
        backend: The backend's name, such as ``s3``.
        config: Its settings.
        folder: The root's directory relative to the stack, for local state files.
        workspace: The workspace whose state is meant.
    """
    if backend == "local":
        path = _text(config.get("path")) or _STATE_FILE
        if os.path.isabs(path):
            return f"local:{posixpath.normpath(path)}"
        return f"local:{posixpath.normpath(posixpath.join(folder, path))}"
    if backend in ("remote", "cloud"):
        spaces = config.get("workspaces")
        first = spaces[0] if isinstance(spaces, list) and spaces else spaces
        name = _text(first.get("name")) if isinstance(first, dict) else None
        organization = _text(config.get("organization"))
        return f"remote:{organization}/{name}" if organization and name else None
    names = _NAMES.get(backend)
    if names is None:
        return None
    parts = [(n, _text(config.get(n))) for n in names]
    needed = [text for name, text in parts if text is not None]
    if len(needed) < min(2, len(names)):
        return None
    place = "/".join(needed)
    return f"{backend}:{place}" + (f"@{workspace}" if workspace != "default" else "")


def own_store(blocks: Sequence[Mapping[str, JSONValue]], folder: str, workspace: str) -> StateStore:
    """Return the store of the root whose ``terraform`` blocks are given."""
    for block in blocks:
        for kind in ("backend", "cloud"):
            found = block.get(kind)
            entries = found if isinstance(found, list) else [found] if found else []
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                labels = entry.get(LABELS_KEY)
                named = labels[0] if isinstance(labels, list) and labels else None
                backend = str(named) if named else "cloud"
                plain = {k: v for k, v in entry.items() if k != LABELS_KEY}
                if kind == "backend" and named is None and len(plain) == 1:  # the JSON syntax
                    backend, inner = next(iter(plain.items()))
                    entry = inner if isinstance(inner, dict) else {}
                return StateStore(store=state_store(backend, entry, folder, workspace))
    return StateStore(store=state_store("local", {}, folder, workspace))


def read_store(address: str, values: Mapping[str, HclValue], folder: str) -> StateStore:
    """Return the store a ``terraform_remote_state`` data source reads."""
    backend = _text(to_json_value(values.get("backend")))
    config = to_json_value(values.get("config"))
    if isinstance(config, list) and config:
        config = config[0]
    workspace = _text(to_json_value(values.get("workspace"))) or "default"
    store = (
        state_store(backend, config, folder, workspace)
        if backend is not None and isinstance(config, dict)
        else None
    )
    return StateStore(store=store, read_by=address)


_SECRET: Final = re.compile(r"secret|password|passwd|token|private|credential|api_?key", re.I)


def stack_outputs(
    outputs: Mapping[str, HclValue], targets: Mapping[str, list[str]], sensitive: set[str]
) -> list[StackOutput]:
    """Return a root's outputs; the value of one that may be a secret is left out."""
    out: list[StackOutput] = []
    for name in sorted(outputs):
        value = to_json_value(outputs[name])
        shown = value if isinstance(value, str) and len(value) <= 500 else None
        if name in sensitive or _SECRET.search(name):
            shown = None
        out.append(StackOutput(name=name, value=shown, targets=list(targets.get(name, ()))))
    return out
