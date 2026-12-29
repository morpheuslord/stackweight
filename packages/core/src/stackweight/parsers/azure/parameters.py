"""Read parameter values for a root: parameter files and values the person sets."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any, Final

from stackweight.models.parsed_stack import StackWarning
from stackweight.models.values import JSONValue
from stackweight.parsers.azure.arm.reader import JsonError, read_json
from stackweight.parsers.azure.blanks import Blank, clean_text
from stackweight.parsers.azure.engine import RootValue
from stackweight.parsers.azure.evaluator import MISSING, get_member
from stackweight.parsers.azure.files import StackFiles
from stackweight.parsers.azure.limits import MAX_FILE_BYTES

__all__ = [
    "PARAMETERS_SCHEMA",
    "companion_files",
    "is_parameter_file",
    "override_values",
    "read_parameters",
    "read_text",
]

PARAMETERS_SCHEMA: Final = "deploymentparameters.json"
"""The end of the ``$schema`` of a parameter file."""


def is_parameter_file(data: object) -> bool:
    """Whether a JSON document holds parameter values."""
    schema = data.get("$schema") if isinstance(data, Mapping) else None
    return isinstance(schema, str) and schema.rstrip("#").lower().endswith(PARAMETERS_SCHEMA)


def companion_files(template: str, files: StackFiles) -> list[str]:
    """Return the parameter files named after a template that are in the stack.

    ``main.bicep`` takes ``main.bicepparam`` or ``main.parameters.json``, the names the Azure
    tools look for. A file for one environment (``main.prod.bicepparam``) is never picked by
    itself, because nothing says which one a person means.
    """
    path = PurePosixPath(template)
    stem = path.with_suffix("")
    names = [f"{stem}.bicepparam", f"{stem}.parameters.json"]
    return [n for n in names if files.exists(n)]


def read_parameters(text: str, name: str, warnings: list[StackWarning]) -> dict[str, RootValue]:
    """Read a JSON parameter file, with or without the ``{value: ...}`` around each value."""
    try:
        data = read_json(clean_text(text))
    except JsonError as exc:
        message = f"parameter file {name} was not read: {exc}"
        warnings.append(StackWarning(code="azure_parameters", message=message))
        return {}
    if not isinstance(data, Mapping):
        message = f"parameter file {name} was not read: expected an object with the parameters"
        warnings.append(StackWarning(code="azure_parameters", message=message))
        return {}
    values = get_member(data, "parameters")
    values = values if isinstance(values, Mapping) else data
    out: dict[str, RootValue] = {}
    for key, entry in values.items():
        if key.startswith("$") or key == "contentVersion":
            continue
        out[key] = RootValue(_entry(key, entry), name)
    return out


def _entry(key: str, entry: Any) -> Any:  # noqa: ANN401
    if not isinstance(entry, Mapping):
        return entry
    value = get_member(entry, "value")
    if value is not MISSING:
        return value
    if get_member(entry, "reference") is not MISSING:
        reason = f"parameter {key} is read from a key vault"
        return Blank(f"secret:{key}", key, frozenset({reason}))
    return dict(entry)


def read_text(path: Path) -> str | None:
    """Return the text of a parameter file a person named, or ``None`` when it is not text."""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None


def override_values(overrides: Mapping[str, JSONValue]) -> dict[str, RootValue]:
    """Return the values a person set one by one."""
    return {name: RootValue(value, "") for name, value in overrides.items()}
