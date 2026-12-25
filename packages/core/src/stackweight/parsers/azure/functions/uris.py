"""Functions that build and read URIs."""

from __future__ import annotations

import base64
import binascii
import re
from typing import Any, Final
from urllib.parse import quote, unquote, unquote_to_bytes, urlsplit

from stackweight.parsers.azure.blanks import EvalError
from stackweight.parsers.azure.evaluator import Evaluator, get_member
from stackweight.parsers.azure.functions.base import Registry, string

FUNCTIONS: Final = Registry()
_BASE: Final = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://[^/]*)(/.*)?$", re.DOTALL)
_DEFAULT_PORTS: Final = {"http": 80, "https": 443, "ftp": 21}


@FUNCTIONS.add("uri", 2, blanks="any")
def _uri(ev: Evaluator, args: list[Any]) -> str:
    base, relative = ev.text(args[0]), ev.text(args[1])
    if _BASE.match(relative):
        return relative
    match = _BASE.match(base)
    if match is None:  # a base that starts with a blank still keeps its last folder
        return base[: base.rfind("/") + 1] + relative
    host, path = match[1], match[2] or "/"
    if relative.startswith("/"):
        return host + relative
    folders = path[: path.rfind("/") + 1].split("/")[1:-1]
    parts = relative.split("/")
    while parts and parts[0] in (".", ".."):
        if parts.pop(0) == ".." and folders:
            folders.pop()
    return "/".join([host, *folders, *parts])


@FUNCTIONS.add("uriComponent", 1, blanks="inside", text=True)
def _uri_component(_ev: Evaluator, args: list[Any]) -> str:
    return quote(string("uriComponent", args[0]), safe="-_.~\ue000\ue001")


@FUNCTIONS.add("uriComponentToString", 1, text=True)
def _uri_to_string(_ev: Evaluator, args: list[Any]) -> str:
    return unquote(string("uriComponentToString", args[0]))


@FUNCTIONS.add("dataUri", 1, text=True)
def _data_uri(ev: Evaluator, args: list[Any]) -> str:
    raw = ev.text(args[0]).encode("utf-8", "replace")
    return "data:text/plain;charset=utf8;base64," + base64.b64encode(raw).decode("ascii")


@FUNCTIONS.add("dataUriToString", 1, text=True)
def _data_uri_to_string(_ev: Evaluator, args: list[Any]) -> str:
    head, comma, body = string("dataUriToString", args[0]).partition(",")
    if not head.startswith("data:") or not comma:
        raise EvalError("dataUriToString needs a data URI")
    try:
        raw = base64.b64decode(body) if head.endswith(";base64") else unquote_to_bytes(body)
        return raw.decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        raise EvalError("dataUriToString cannot read the text") from None


@FUNCTIONS.add("parseUri", 1)
def _parse_uri(_ev: Evaluator, args: list[Any]) -> dict[str, Any]:
    parts = urlsplit(string("parseUri", args[0]))
    if not parts.scheme or not parts.hostname:
        raise EvalError("parseUri needs a full URI")
    port = parts.port
    out: dict[str, Any] = {
        "scheme": parts.scheme,
        "host": parts.hostname,
        "port": None if port == _DEFAULT_PORTS.get(parts.scheme) else port,
    }
    if parts.path:
        out["path"] = parts.path
    if parts.query:
        out["query"] = f"?{parts.query}"
    return out


@FUNCTIONS.add("buildUri", 1)
def _build_uri(_ev: Evaluator, args: list[Any]) -> str:
    def part(name: str) -> str:
        value = get_member(args[0], name)
        return "" if not isinstance(value, str | int) else str(value)

    port, query = part("port"), part("query")
    path = part("path") or "/"
    return "".join(
        [
            f"{part('scheme')}://{part('host')}",
            f":{port}" if port else "",
            path if path.startswith("/") else f"/{path}",
            f"?{query.removeprefix('?')}" if query else "",
        ]
    )
