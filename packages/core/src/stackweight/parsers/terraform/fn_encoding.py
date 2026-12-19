"""Encoding and hashing functions.

``yamldecode`` reads untrusted text, so it counts alias events first and refuses documents
with more than ``MAX_YAML_ALIASES`` aliases (an alias bomb otherwise expands without bound),
and it does not turn timestamps into date objects, matching Terraform, which keeps them as
strings.
"""

from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import io
import json
import math
from urllib.parse import quote_plus

import yaml

from stackweight.parsers.terraform.fnbase import HclFunction, arity, fn
from stackweight.parsers.terraform.hclvalues import (
    EvalError,
    HclValue,
    format_number,
    to_json_value,
    to_string,
)

MAX_YAML_ALIASES = 1000
_HTML_ESCAPES = {"<": "\\u003c", ">": "\\u003e", "&": "\\u0026", "\u2028": "\\u2028"}


class _YamlLoader(yaml.SafeLoader):
    """Safe loader that leaves timestamps as strings."""


_YamlLoader.yaml_implicit_resolvers = {
    first: [r for r in resolvers if r[0] != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


@fn("base64decode")
def _base64decode(*args: HclValue) -> HclValue:
    arity("base64decode", args, 1)
    try:
        return base64.b64decode(to_string(args[0]), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError) as exc:
        raise EvalError(f"base64decode: {exc}") from exc


@fn("base64encode")
def _base64encode(*args: HclValue) -> HclValue:
    arity("base64encode", args, 1)
    return base64.b64encode(to_string(args[0]).encode("utf-8")).decode("ascii")


@fn("csvdecode")
def _csvdecode(*args: HclValue) -> HclValue:
    arity("csvdecode", args, 1)
    try:
        rows = list(csv.reader(io.StringIO(to_string(args[0]), newline=""), strict=True))
    except csv.Error as exc:
        raise EvalError(f"csvdecode: {exc}") from exc
    if not rows:
        return []
    header, out = rows[0], list[HclValue]()
    for row in rows[1:]:
        if len(row) != len(header):
            raise EvalError("csvdecode: a row has a different number of fields from the header")
        record: dict[str, HclValue] = dict(zip(header, row, strict=True))
        out.append(record)
    return out


@fn("jsondecode")
def _jsondecode(*args: HclValue) -> HclValue:
    arity("jsondecode", args, 1)
    try:
        return _plain(json.loads(to_string(args[0])))
    except json.JSONDecodeError as exc:
        raise EvalError(f"jsondecode: {exc}") from exc


def json_encode(value: HclValue) -> str:
    """Encode as Terraform's ``jsonencode`` does: compact, sorted keys, HTML-safe escapes."""
    text = json.dumps(
        to_json_value(value), separators=(",", ":"), sort_keys=True, ensure_ascii=False
    )
    for char, escape in _HTML_ESCAPES.items():
        text = text.replace(char, escape)
    return text.replace("\u2029", "\\u2029")


@fn("jsonencode")
def _jsonencode(*args: HclValue) -> HclValue:
    arity("jsonencode", args, 1)
    return json_encode(args[0])


@fn("urlencode")
def _urlencode(*args: HclValue) -> HclValue:
    arity("urlencode", args, 1)
    return quote_plus(to_string(args[0]), safe="~")


def _plain(value: object) -> HclValue:
    """Convert decoded JSON or YAML data into evaluator values."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise EvalError("decoded number is not finite")
        return value
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {_key(k): _plain(v) for k, v in value.items()}
    raise EvalError(f"unsupported decoded value of type {type(value).__name__}")


def _key(key: object) -> str:
    if isinstance(key, str):
        return key
    plain = _plain(key)
    if isinstance(plain, list | dict):
        raise EvalError("a decoded map key must be a string, number or bool")
    return to_string(plain) if plain is not None else "null"


@fn("yamldecode")
def _yamldecode(*args: HclValue) -> HclValue:
    arity("yamldecode", args, 1)
    text = to_string(args[0])
    try:
        aliases = sum(isinstance(e, yaml.AliasEvent) for e in yaml.parse(text, Loader=_YamlLoader))
        if aliases > MAX_YAML_ALIASES:
            raise EvalError(f"yamldecode: more than {MAX_YAML_ALIASES} aliases")
        loader = _YamlLoader(text)
        try:
            return _plain(loader.get_single_data())
        finally:
            loader.dispose()
    except yaml.YAMLError as exc:
        raise EvalError(f"yamldecode: {str(exc).splitlines()[0]}") from exc


def _yaml_scalar(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return format_number(value)
    return json.dumps(str(value), ensure_ascii=False)


def _yaml_lines(value: object) -> list[str]:
    """Emit block-style YAML in the shape Terraform's ``yamlencode`` produces."""
    if isinstance(value, dict) and value:
        lines: list[str] = []
        for key in sorted(value):
            item = value[key]
            name = json.dumps(key, ensure_ascii=False)
            if isinstance(item, dict | list) and item:
                lines.append(f"{name}:")
                pad = "  " if isinstance(item, dict) else ""
                lines.extend(pad + line for line in _yaml_lines(item))
            else:
                lines.append(f"{name}: {_yaml_lines(item)[0]}")
        return lines
    if isinstance(value, list) and value:
        lines = []
        for item in value:
            inner = _yaml_lines(item)
            lines.append("- " + inner[0])
            lines.extend("  " + line for line in inner[1:])
        return lines
    if isinstance(value, dict | list):
        return ["{}" if isinstance(value, dict) else "[]"]
    return [_yaml_scalar(value)]


@fn("yamlencode")
def _yamlencode(*args: HclValue) -> HclValue:
    arity("yamlencode", args, 1)
    return "\n".join(_yaml_lines(to_json_value(args[0]))) + "\n"


def _digest(name: str, args: tuple[HclValue, ...]) -> str:
    arity(name, args, 1)
    return hashlib.new(name, to_string(args[0]).encode("utf-8"), usedforsecurity=False).hexdigest()


@fn("md5")
def _md5(*args: HclValue) -> HclValue:
    return _digest("md5", args)


@fn("sha1")
def _sha1(*args: HclValue) -> HclValue:
    return _digest("sha1", args)


@fn("sha256")
def _sha256(*args: HclValue) -> HclValue:
    return _digest("sha256", args)


FUNCTIONS: list[HclFunction] = [
    _base64decode,
    _base64encode,
    _csvdecode,
    _jsondecode,
    _jsonencode,
    _urlencode,
    _yamldecode,
    _yamlencode,
    _md5,
    _sha1,
    _sha256,
]
