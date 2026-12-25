"""Take passwords and keys out of what was read, before anybody keeps or sends it.

Nothing Stackweight works out needs them, and a scan is stored, compared and shown to the
whole team. What a setting is called says that it holds a secret; so does Terraform's
``sensitive``. The setting stays, because that it is there can matter; its value goes.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Iterable
from typing import Final

from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from stackweight.models.values import JSONValue

__all__ = ["NOT_KEPT", "strings_in", "without_secret_values", "without_values"]

NOT_KEPT: Final = "(not kept)"
"""What stands where a secret was."""

_NAME: Final = re.compile(
    r"(?:^|[_\-.])(?:pass(?:word|wd|phrase)?|pwd|secret|secret_?(?:string|binary|value|key)"
    r"|secret_?access_?key|private_?key(?:_?pem)?|(?:auth|access|api|bearer|refresh|bot)_?token"
    r"|token|api_?key|(?:shared|account|signing|encryption|master)_?key|credentials?"
    r"|connection_?string)$",
    re.I,
)
_HUMP: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_IN_ADDRESS: Final = re.compile(r"(?<=://)([^\s/:@\"']*):([^\s/@\"']+)@")
_IN_SCRIPT: Final = re.compile(
    r"(?im)\b([a-z0-9_]*(?:password|passwd|secret|token|api_?key|private_?key|access_?key)"
    r"\s*[=:]\s*)(\"[^\"\n]*\"|'[^'\n]*'|[^\s\"';&|]+)"
)
_KEY_BLOCK: Final = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S
)
_REFERENCES: Final = ("arn:", "projects/", "/subscriptions/", "${", "{{", "alias/", "kms:")
"""How a value starts that says where a secret or key is, and not what it is."""
_INSIDE: Final = 8
"""Only values this long are also looked for inside other text."""


def _is_secret(name: str) -> bool:
    return _NAME.search(_HUMP.sub("_", name)) is not None


def _hidden(value: JSONValue) -> JSONValue:
    """Hide what a secret setting holds; a switch, a number or a reference is no secret."""
    if isinstance(value, str):
        return value if not value or value.startswith(_REFERENCES) else NOT_KEPT
    if isinstance(value, list):
        return [_hidden(v) for v in value]
    if isinstance(value, dict):
        return {k: _hidden(v) for k, v in value.items()}
    return value


def _text(value: str) -> str:
    """Hide the secrets in a longer text: an address, a script, or JSON kept as text."""
    if len(value) < _INSIDE:
        return value
    if value[0] in "[{":
        try:
            data = json.loads(value)
        except ValueError:
            data = None
        if data is not None:
            changed = _walk(data)
            return value if changed == data else json.dumps(changed)
    if "://" in value:
        value = _IN_ADDRESS.sub(r"\1:not-kept@", value)  # still an address
    if "PRIVATE KEY" in value:
        value = _KEY_BLOCK.sub(NOT_KEPT, value)
    if "\n" in value:
        value = _IN_SCRIPT.sub(rf"\1{NOT_KEPT}", value)
    return value


def _walk(value: JSONValue) -> JSONValue:
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, list):
        return [_walk(v) for v in value]
    if not isinstance(value, dict):
        return value
    named = next(
        (v for k in ("name", "Name", "key", "Key") if isinstance(v := value.get(k), str)), ""
    )
    out: dict[str, JSONValue] = {}
    for key, held in value.items():
        # {"name": "DB_PASSWORD", "value": "..."}, as containers and tasks list them
        of_named = key in ("value", "Value") and bool(named) and _is_secret(named)
        out[key] = _hidden(held) if of_named or _is_secret(key) else _walk(held)
    return out


def _changed(
    resources: Iterable[Resource], change: Callable[[str, JSONValue], JSONValue]
) -> list[Resource]:
    out = []
    for resource in resources:
        new = {}
        for name, held in resource.attributes.items():
            if held.value is None or isinstance(held.value, bool | int | float):
                continue
            value = change(name, held.value)
            if value != held.value:
                new[name] = held.model_copy(update={"value": value})
        if new:
            resource = resource.model_copy(update={"attributes": {**resource.attributes, **new}})
        out.append(resource)
    return out


def without_secret_values(stack: ParsedStack) -> ParsedStack:
    """Return a stack without the values of settings that are called a password, key or token."""

    def change(name: str, value: JSONValue) -> JSONValue:
        return _hidden(value) if _is_secret(name) else _walk(value)

    return stack.model_copy(update={"resources": _changed(stack.resources, change)})


def strings_in(value: JSONValue) -> set[str]:
    """Return every text in a value."""
    if isinstance(value, str):
        return {value} if value else set()
    if isinstance(value, dict):
        return {s for v in value.values() for s in strings_in(v)}
    if isinstance(value, list):
        return {s for v in value for s in strings_in(v)}
    return set()


def without_values(value: JSONValue, secrets: Collection[str]) -> JSONValue:
    """Return a value without the given texts, which somebody marked as sensitive."""
    if isinstance(value, str):
        if value in secrets:
            return NOT_KEPT
        for secret in sorted(secrets, key=len, reverse=True):
            if len(secret) >= _INSIDE:
                value = value.replace(secret, NOT_KEPT)
        return value
    if isinstance(value, list):
        return [without_values(v, secrets) for v in value]
    if isinstance(value, dict):
        return {k: without_values(v, secrets) for k, v in value.items()}
    return value
