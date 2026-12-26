"""Hide the secrets of a whole parsed stack, whatever format it came from.

Every parsed stack passes here before it is written, sent or stored, and the server passes what
an agent sends through it again. Doing it twice changes nothing.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from itertools import groupby, takewhile
from typing import Any, Final
from urllib.parse import quote

from stackweight.hiding.names import is_secret_name
from stackweight.hiding.values import HIDDEN, Hider, hide_message, worth_looking_for
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue

__all__ = ["without_secrets"]

_HOLDS_SECRET: Final = re.compile(r"_(?:secret|credential|password|token)s?(?:_version|_v\d)?$")
"""Types whose value is a secret, such as ``azurerm_key_vault_secret``."""
_HOLDERS: Final = frozenset(
    {"value", "data", "data_json", "content", "plaintext_value", "encrypted_value", "string_data"}
    | {"binary_data", "secret_data", "secret_string"}
)
_NAMES: Final = frozenset({"secrets", "image_pull_secrets"})
"""Attributes of a Kubernetes object that list the Secrets it uses, by name."""
_MAX_SHARED: Final = 40
_PLACES: Final = ("region", "zone", "network_id", "subnet_id")


def _any_of(texts: Sequence[str], depth: int = 0) -> str:
    """Return an expression for any of the sorted ``texts``, the longest first.

    What they start with in common is written once, so a stack with thousands of secrets is
    searched as fast as one with a few.
    """
    pairs = zip(texts[0], texts[-1], strict=False)
    start = "".join(a for a, _ in takewhile(lambda pair: pair[0] == pair[1], pairs))
    rest = [t[len(start) :] for t in texts if len(t) > len(start)]
    if depth == _MAX_SHARED:
        longest = sorted(rest, key=len, reverse=True)
        parts = [re.escape(t) for t in longest]
    else:
        groups = [list(g) for _, g in groupby(rest, key=lambda t: t[0])]
        parts = [_any_of(g, depth + 1) if len(g) > 1 else re.escape(g[0]) for g in groups]
    if not parts:
        return re.escape(start)
    return f"{re.escape(start)}(?:{'|'.join(parts)}){'?' if len(rest) < len(texts) else ''}"


class _Copies:
    """Finds the copies of known secrets in other texts."""

    def __init__(self, secrets: Iterable[str]) -> None:
        forms: set[str] = set()
        for secret in secrets:
            forms |= {secret, json.dumps(secret, ensure_ascii=False)[1:-1], quote(secret, safe="")}
        self.pattern = re.compile(_any_of(sorted(forms))) if forms else None

    def text(self, text: str) -> str:
        return self.pattern.sub(HIDDEN, text) if self.pattern is not None else text

    def value(self, value: Any) -> Any:  # noqa: ANN401
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.value(v) for v in value]
        if isinstance(value, dict):
            return {k: self.value(v) for k, v in value.items()}
        return value


def _with(value: AttrValue, new: Any, reason: str | None) -> AttrValue:  # noqa: ANN401
    if new == value.value and reason == value.reason:
        return value
    return value.model_copy(update={"value": new, "reason": reason})


def _message(value: AttrValue) -> str | None:
    return hide_message(value.reason) if value.reason else value.reason


def _hidden_resource(resource: Resource, hider: Hider) -> Resource:
    plain = {k: v.value for k, v in resource.attributes.items()}
    names = {k: v for k, v in plain.items() if k in _NAMES and resource.provider == "kubernetes"}
    secret = _HOLDS_SECRET.search(resource.type) is not None
    if secret:
        held = {k: hider.secret(v, "password") for k, v in plain.items() if k in _HOLDERS}
        plain = {**hider.mapping({k: v for k, v in plain.items() if k not in held}), **held}
    else:
        plain = hider.mapping(plain)
    plain = {**plain, **names}
    attributes = {k: _with(v, plain[k], _message(v)) for k, v in resource.attributes.items()}
    if all(attributes[k] is v for k, v in resource.attributes.items()):
        return resource
    return resource.model_copy(update={"attributes": attributes})


def _swept_resource(resource: Resource, copies: _Copies) -> Resource:
    def swept(value: AttrValue) -> AttrValue:
        reason = copies.text(value.reason) if value.reason else value.reason
        return _with(value, copies.value(value.value), reason)

    places = {k: swept(getattr(resource.placement, k)) for k in _PLACES}
    return resource.model_copy(
        update={
            "attributes": {k: swept(v) for k, v in resource.attributes.items()},
            "placement": Placement(**places),
        }
    )


def _said(text: str, copies: _Copies) -> str:
    return copies.text(hide_message(text))


def without_secrets(stack: ParsedStack, found: Iterable[str] = ()) -> ParsedStack:
    """Return ``stack`` with every secret value in it replaced by ``***``.

    Args:
        stack: The parsed stack.
        found: Secrets the parser met that may be anywhere in it, such as the text of a file.
    """
    hider = Hider()
    resources = [_hidden_resource(r, hider) for r in stack.resources]
    outputs = [
        o.model_copy(
            update={"value": HIDDEN if is_secret_name(o.name) else hider.text(o.value, o.name)}
        )
        if o.value is not None
        else o
        for o in stack.outputs
    ]
    # A text that is part of an address names something; it is no secret.
    addresses = "\n".join(r.address for r in stack.resources)
    known = {s for s in (*hider.found, *found) if worth_looking_for(s) and s not in addresses}
    copies = _Copies(known)
    if known:
        resources = [_swept_resource(r, copies) for r in resources]
        outputs = [o.model_copy(update={"value": copies.value(o.value)}) for o in outputs]
    return stack.model_copy(
        update={
            "resources": resources,
            "outputs": outputs,
            "unknowns": [
                u.model_copy(update={"reason": _said(u.reason, copies)}) for u in stack.unknowns
            ],
            "warnings": [
                w.model_copy(
                    update={
                        "message": _said(w.message, copies),
                        "what": _said(w.what, copies) if w.what is not None else None,
                    }
                )
                for w in stack.warnings
            ],
            "links": [
                link.model_copy(update={"reason": _said(link.reason, copies)})
                for link in stack.links
            ],
        }
    )
