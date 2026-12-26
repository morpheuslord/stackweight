"""``format`` and ``formatlist``: the subset of Go's verbs Terraform documents.

Supported verbs: ``%% %v %#v %t %b %d %o %x %X %e %E %f %g %G %s %q`` with the flags
``- + # 0`` and space, a width, a precision and an explicit argument index ``%[n]``.
"""

from __future__ import annotations

import json
import re

from stackweight.parsers.terraform.fnbase import HclFunction, fn
from stackweight.parsers.terraform.hclvalues import (
    EvalError,
    HclValue,
    checked_text,
    format_number,
    to_bool,
    to_json_value,
    to_number,
    to_string,
)

MAX_FORMAT_WIDTH = 4096
_VERB = re.compile(r"%([-+# 0]*)(?:\[(\d+)\])?(\d+)?(?:\.(\d+))?([a-zA-Z%])")


def format_string(template: str, args: list[HclValue]) -> str:
    """Format ``args`` into ``template`` with Terraform's rules.

    Raises:
        EvalError: for unknown verbs, missing or unused arguments and wrong argument types.
    """
    out: list[str] = []
    position, next_arg, used = 0, 0, set()
    for match in _VERB.finditer(template):
        out.append(template[position : match.start()])
        position = match.end()
        flags, index, width, precision, verb = match.groups()
        if max(int(width or 0), int(precision or 0)) > MAX_FORMAT_WIDTH:
            raise EvalError(f"format: width and precision may not exceed {MAX_FORMAT_WIDTH}")
        if verb == "%":
            out.append("%")
            continue
        if index is not None:
            next_arg = int(index) - 1
        if not 0 <= next_arg < len(args):
            raise EvalError(f"format: not enough arguments for {match.group(0)}")
        used.add(next_arg)
        out.append(_verb(verb, flags, width, precision, args[next_arg]))
        checked_text(sum(map(len, out)) if len(out[-1]) > 1000 else 0)
        next_arg += 1
    out.append(template[position:])
    if len(used) < len(args):
        raise EvalError("format: too many arguments")
    return "".join(out)


def _verb(verb: str, flags: str, width: str | None, precision: str | None, value: HclValue) -> str:
    if verb == "v" and "#" in flags:
        return json.dumps(to_json_value(value), separators=(",", ":"), sort_keys=True)
    text: str
    kind = ""
    match verb:
        case "v":
            text = _default_text(value)
        case "s":
            text = to_string(value)
        case "q":
            text = json.dumps(to_string(value), ensure_ascii=False)
        case "t":
            text = "true" if to_bool(value) else "false"
        case "d" | "b" | "o" | "x" | "X":
            number = to_number(value)
            if not isinstance(number, int):
                raise EvalError(f"format: %{verb} needs a whole number, got {number}")
            return _apply(number, flags, width, None, {"d": "d"}.get(verb, verb))
        case "e" | "E" | "f" | "g" | "G":
            return _apply(float(to_number(value)), flags, width, precision, verb)
        case _:
            raise EvalError(f"format: unsupported verb %{verb}")
    if precision is not None:
        text = text[: int(precision)]
    return _apply(text, flags, width, None, kind)


def _default_text(value: HclValue) -> str:
    if isinstance(value, list | dict):
        return json.dumps(to_json_value(value), separators=(",", ":"), sort_keys=True)
    if value is None:
        return "null"
    if isinstance(value, int | float) and not isinstance(value, bool):
        return format_number(value)
    return to_string(value)


def _apply(
    value: str | int | float, flags: str, width: str | None, precision: str | None, kind: str
) -> str:
    align = "<" if "-" in flags else ">"
    sign = "+" if "+" in flags else (" " if " " in flags else "")
    alt = "#" if "#" in flags and kind in ("b", "o", "x", "X") else ""
    zero = "0" if "0" in flags and "-" not in flags and not isinstance(value, str) else ""
    if zero:
        align = "="
    spec = f"{align}{sign if not isinstance(value, str) else ''}{alt}{zero}{width or ''}"
    if precision is not None:
        spec += f".{precision}"
    return format(value, spec + kind)


@fn("format")
def _format(*args: HclValue) -> HclValue:
    if not args:
        raise EvalError("format: needs a format string")
    return format_string(to_string(args[0]), list(args[1:]))


@fn("formatlist")
def _formatlist(*args: HclValue) -> HclValue:
    if not args:
        raise EvalError("formatlist: needs a format string")
    template, rest = to_string(args[0]), list(args[1:])
    lengths = {len(a) for a in rest if isinstance(a, list)}
    if len(lengths) > 1:
        raise EvalError("formatlist: list arguments must all have the same length")
    count = lengths.pop() if lengths else 1
    return [
        format_string(template, [a[i] if isinstance(a, list) else a for a in rest])
        for i in range(count)
    ]


FUNCTIONS: list[HclFunction] = [_format, _formatlist]
