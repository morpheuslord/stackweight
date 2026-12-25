"""Take secret values out of Kubernetes objects declared through Terraform.

A Secret's keys say what an application expects and are kept; its values are nobody's
business and never leave the parser. ``helm_release`` values marked sensitive are the same.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from stackweight.models.values import AttrValue, JSONValue

__all__ = ["without_secrets"]

_NOT_KEPT: Final = "(not kept)"
_EMPTY_OBJECT: Final = "apiVersion: v1\nkind: Secret\nmetadata: {name: not-kept}\n"
_SECRET_TYPES: Final = frozenset(
    {"kubernetes_secret", "kubernetes_secret_v1", "kubernetes_secret_v1_data"}
)
_VALUES: Final = frozenset({"data", "binary_data", "string_data", "stringData", "data_wo"})
_HOLDERS: Final = {"kubernetes_manifest": "manifest", "kubectl_manifest": "yaml_body"}


def _hidden(value: JSONValue) -> JSONValue:
    if isinstance(value, dict):
        return dict.fromkeys(value, _NOT_KEPT)
    return None if value is None else _NOT_KEPT


def _object(value: JSONValue) -> JSONValue:
    """Hide the values of an object that is a Secret; others stay as they are."""
    if isinstance(value, str):
        # Text whose kind is hard to see is hidden when it may be a Secret.
        return _EMPTY_OBJECT if "Secret" in value and "data" in value.lower() else value
    if not isinstance(value, dict) or value.get("kind") != "Secret":
        return value
    return {k: _hidden(v) if k in _VALUES else v for k, v in value.items()}


def _settings(value: JSONValue) -> JSONValue:
    """Hide the ``value`` of each ``set_sensitive`` block."""
    if not isinstance(value, list):
        return _hidden(value)
    return [
        {k: _NOT_KEPT if k == "value" else v for k, v in block.items()}
        if isinstance(block, dict)
        else _NOT_KEPT
        for block in value
    ]


def without_secrets(type_: str, attributes: Mapping[str, AttrValue]) -> dict[str, AttrValue]:
    """Return a resource's attributes without the secret values it holds."""
    out = dict(attributes)
    if type_ in _SECRET_TYPES:
        hide = {name: _hidden for name in _VALUES}
    elif type_ in _HOLDERS:
        hide = {_HOLDERS[type_]: _object}
    elif type_ == "helm_release":
        hide = {"set_sensitive": _settings}
    else:
        return out
    for name, change in hide.items():
        if name in out:
            out[name] = out[name].model_copy(update={"value": change(out[name].value)})
    return out
