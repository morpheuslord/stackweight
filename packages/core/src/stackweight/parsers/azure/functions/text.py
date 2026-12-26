"""String functions. Comparisons ignore case except in ``contains``, as Azure documents."""

from __future__ import annotations

import base64
import binascii
import json
import re
from collections.abc import Mapping
from typing import Any, Final

from stackweight.characters import load_json
from stackweight.parsers.azure.arm.reader import JsonError, read_json
from stackweight.parsers.azure.blanks import Blank, EvalError, LimitReached, has_token, key_of
from stackweight.parsers.azure.evaluator import Evaluator, type_name
from stackweight.parsers.azure.functions.base import Registry, number, reject, string
from stackweight.parsers.azure.limits import MAX_TEXT

FUNCTIONS: Final = Registry()
_PLACE: Final = re.compile(r"\{\{|\}\}|\{(\d{1,3})(?:,(-?\d{1,4}))?(?::([^{}]*))?\}")
_NUMBER_FORMAT: Final = re.compile(r"^([DdNnXxFf])(\d{0,2})$")
_CUSTOM_FORMAT: Final = re.compile(r"^0{1,30}$")
_BARE_FRACTION: Final = re.compile(r"^\s*-?\.\d{1,30}\s*$")
UNIQUE_LENGTH: Final = 13
"""The length of every ``uniqueString``."""


@FUNCTIONS.add("string", 1, blanks="any")
def _string(ev: Evaluator, args: list[Any]) -> str:
    value = args[0]
    if isinstance(value, dict | list | float):
        key_of(value)  # holds the size to the limits before it is written out
        return json.dumps(
            value,
            separators=(",", ":"),
            ensure_ascii=False,
            default=lambda v: ev.blanks.token(v) if isinstance(v, Blank) else type_name(v),
        )
    return ev.text(value)


@FUNCTIONS.add("format", 1, None, blanks="any")
def _format(ev: Evaluator, args: list[Any]) -> str | Blank:
    if isinstance(args[0], Blank):
        return ev.unknown("format", args, [args[0]], text=True)
    values = args[1:]

    def place(match: re.Match[str]) -> str:
        if match[0] in ("{{", "}}"):
            return match[0][0]
        position = int(match[1])
        if position >= len(values):
            raise EvalError(f"format has no value for {{{position}}}")
        text = _formatted(ev, values[position], match[3])
        width = int(match[2] or 0)
        return text.rjust(width) if width >= 0 else text.ljust(-width)

    return _bounded(_PLACE.sub(place, string("format", args[0])))


def _formatted(ev: Evaluator, value: Any, style: str | None) -> str:  # noqa: ANN401
    if isinstance(value, list | Mapping):  # written with single quotes, as the docs show
        return ev.text(value).replace('"', "'")
    if not style or isinstance(value, bool) or not isinstance(value, int):
        return ev.text(value)
    if _CUSTOM_FORMAT.match(style):
        style = f"D{len(style)}"
    match = _NUMBER_FORMAT.match(style)
    if match is None:
        raise EvalError(f"format {style!r} is not supported")
    digits = int(match[2]) if match[2] else None
    sign = "-" if value < 0 else ""
    match match[1].upper():
        case "D":
            return sign + str(abs(value)).zfill(digits or 0)
        case "X":
            text = format(value & 0xFFFFFFFFFFFFFFFF, "X").zfill(digits or 0)
            return text if match[1] == "X" else text.lower()
        case "F":
            return f"{value:.{2 if digits is None else digits}f}"
        case _:
            # .NET Core writes N with two decimals; ARM with {0:N0} has none.
            return f"{value:,.{2 if digits is None else digits}f}"


def _bounded(text: str) -> str:
    if len(text) > MAX_TEXT:
        raise LimitReached("an expression builds a text that is too long")
    return text


@FUNCTIONS.add("toLower", 1, blanks="inside", text=True)
def _to_lower(_ev: Evaluator, args: list[Any]) -> str:
    return string("toLower", args[0]).lower()


@FUNCTIONS.add("toUpper", 1, blanks="inside", text=True)
def _to_upper(_ev: Evaluator, args: list[Any]) -> str:
    return string("toUpper", args[0]).upper()


@FUNCTIONS.add("trim", 1, blanks="inside", text=True)
def _trim(_ev: Evaluator, args: list[Any]) -> str:
    return string("trim", args[0]).strip()


@FUNCTIONS.add("replace", 3, blanks="inside", text=True)
def _replace(ev: Evaluator, args: list[Any]) -> str:
    text, old, new = (string("replace", a) for a in args)
    if not old or has_token(old):
        return text
    if old.isdigit() and has_token(text):  # the digits of a token are not text
        parts = [
            ev.blanks.token(p) if isinstance(p, Blank) else p.replace(old, new)
            for p in ev.blanks.pieces(text)
        ]
        return _bounded("".join(parts))
    if len(new) > len(old) and text.count(old) * len(new) > MAX_TEXT:
        raise LimitReached("an expression builds a text that is too long")
    return text.replace(old, new)


@FUNCTIONS.add("split", 2, blanks="inside")
def _split(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    text = string("split", args[0])
    marks = args[1] if isinstance(args[1], list) else [args[1]]
    marks = [string("split", m) for m in marks]
    if any(has_token(m) for m in marks) or not all(marks):
        found = ev.blanks.find(args)
        if found:
            return ev.unknown("split", args, found)
        return [text]
    if has_token(text) and marks != ["/"]:
        # A name can hold the separator, so its parts are not known. Only a slash is safe:
        # texts with one are ids and full names, whose parts never hold another.
        return ev.unknown("split", args, ev.blanks.within(text))
    parts = re.split("|".join(re.escape(m) for m in marks), text)
    return [ev.blanks.value(p) for p in parts]


@FUNCTIONS.add("join", 2, blanks="inside")
def _join(ev: Evaluator, args: list[Any]) -> str:
    if not isinstance(args[0], list):
        reject("join", args[0], "a list")
    mark = ev.text(args[1])
    parts = [ev.text(v) for v in args[0]]
    if sum(map(len, parts)) + len(mark) * len(parts) > MAX_TEXT:
        raise LimitReached("an expression builds a text that is too long")
    return mark.join(parts)


@FUNCTIONS.add("substring", 2, 3, blanks="inside", text=True)
def _substring(ev: Evaluator, args: list[Any]) -> str | Blank:
    text, start = string("substring", args[0]), number("substring", args[1])
    length = number("substring", args[2]) if len(args) == 3 else None
    if has_token(text):
        end = start + (length or 0)
        if length is not None and 0 <= start <= end <= len(ev.blanks.prefix(text)):
            return text[start:end]
        if start == 0 and length is None:
            return text
        return ev.unknown("substring", args, ev.blanks.within(text), text=True)
    end = len(text) if length is None else start + length
    if start < 0 or end < start or end > len(text):
        raise EvalError("substring reads past the end of the text")
    return text[start:end]


@FUNCTIONS.add("padLeft", 2, 3, blanks="any", text=True)
def _pad_left(ev: Evaluator, args: list[Any]) -> str | Blank:
    found = ev.blanks.find(args)
    if found:
        return ev.unknown("padLeft", args, found, text=True)
    text = ev.text(args[0])
    width = number("padLeft", args[1])
    fill = string("padLeft", args[2]) if len(args) == 3 else " "
    if len(fill) != 1 or width > MAX_TEXT:
        raise EvalError("padLeft needs one character and a sensible length")
    return text.rjust(width, fill)


@FUNCTIONS.add("startsWith", 2, blanks="inside")
def _starts_with(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    text, start = (string("startsWith", a).lower() for a in args)
    if not has_token(text) and not has_token(start):
        return text.startswith(start)
    known = ev.blanks.prefix(text)
    if not has_token(start) and (known.startswith(start) or not start.startswith(known)):
        return known.startswith(start)
    return ev.unknown("startsWith", args, ev.blanks.find(args))


@FUNCTIONS.add("endsWith", 2, blanks="inside")
def _ends_with(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    text, end = (string("endsWith", a).lower() for a in args)
    if not has_token(text) and not has_token(end):
        return text.endswith(end)
    known = ev.blanks.suffix(text)
    if not has_token(end) and (known.endswith(end) or not end.endswith(known)):
        return known.endswith(end)
    return ev.unknown("endsWith", args, ev.blanks.find(args))


@FUNCTIONS.add("like", 2)
def _like(_ev: Evaluator, args: list[Any]) -> bool:
    text, pattern = (string("like", a).lower() for a in args)
    parts = pattern.split("*")
    if len(parts) == 1:
        return text == pattern
    first, *middle, last = parts
    if not text.startswith(first) or not text.endswith(last) or len(text) < len(first + last):
        return False
    position, end = len(first), len(text) - len(last)
    for part in middle:
        found = text.find(part, position, end)
        if found < 0:
            return False
        position = found + len(part)
    return True


def _loaded(text: str) -> Any:  # noqa: ANN401
    try:
        return load_json(text)
    except json.JSONDecodeError:  # Azure also takes single quotes and bare names
        return read_json(text)


@FUNCTIONS.add("json", 1, blanks="inside")
def _json(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    text = string("json", args[0])
    if _BARE_FRACTION.match(text):  # json('.25') is a common way to write a fraction
        return float(text)
    try:
        return _unwrapped(ev, _loaded(text))
    except JsonError as exc:
        found = ev.blanks.within(text)
        if found:
            return ev.unknown("json", args, found)
        raise EvalError(f"json cannot read the text: {exc}") from None
    except RecursionError:
        raise LimitReached("json text is nested too deeply") from None


def _unwrapped(ev: Evaluator, value: Any) -> Any:  # noqa: ANN401
    if isinstance(value, str):
        return ev.blanks.value(value)
    if isinstance(value, Mapping):
        return {k: _unwrapped(ev, v) for k, v in value.items()}
    if isinstance(value, list):
        return [_unwrapped(ev, v) for v in value]
    return value


@FUNCTIONS.add("base64", 1, text=True)
def _base64(_ev: Evaluator, args: list[Any]) -> str:
    return base64.b64encode(string("base64", args[0]).encode("utf-8", "replace")).decode("ascii")


@FUNCTIONS.add("base64ToString", 1, text=True)
def _base64_to_string(_ev: Evaluator, args: list[Any]) -> str:
    try:
        raw = base64.b64decode(string("base64ToString", args[0]), validate=True)
        return raw.decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        raise EvalError("base64ToString cannot read the text") from None


@FUNCTIONS.add("base64ToJson", 1)
def _base64_to_json(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    return ev.call("json", [_base64_to_string(ev, args)])


@FUNCTIONS.add("uniqueString", 1, None, blanks="any")
def _unique_string(ev: Evaluator, args: list[Any]) -> Blank:
    return _named(ev, "uniqueString", args)


@FUNCTIONS.add("guid", 1, None, blanks="any")
def _guid(ev: Evaluator, args: list[Any]) -> Blank:
    return _named(ev, "guid", args)


@FUNCTIONS.add("getRoleAssignmentName", 1, blanks="any")
def _role_name(ev: Evaluator, args: list[Any]) -> Blank:
    return _named(ev, "guid", args)


def _named(_ev: Evaluator, name: str, args: list[Any]) -> Blank:
    """A generated name: the same arguments give the same name, which only Azure works out.

    The characters are of no use to an estimate, so they are shown as ``{uniqueString}``.
    """
    reason = f"the characters {name} gives are worked out at deployment"
    return Blank(f"{name}({key_of(args)})", f"{{{name}}}", frozenset({reason}), identity=True)
