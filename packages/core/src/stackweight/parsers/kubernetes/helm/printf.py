"""Go's ``printf`` for the verbs charts use (https://pkg.go.dev/fmt)."""

from __future__ import annotations

import json
import re
from typing import Final

from stackweight.characters import character
from stackweight.parsers.kubernetes.helm.errors import TemplateError
from stackweight.parsers.kubernetes.helm.values import shown

__all__ = ["sprintf"]

_VERB: Final = re.compile(
    r"%(?P<flags>[-+# 0]*)(?P<width>\*|[0-9]+)?(?:\.(?P<precision>\*|[0-9]+)?)?"
    r"(?:\[(?P<place>[0-9]{1,4})\])?(?P<verb>[a-zA-Z%])"
)
_MAX_WIDTH: Final = 10_000


_TYPES: Final = {
    bool: "bool", str: "string", int: "int", float: "float64", type(None): "<nil>",
    list: "[]interface {}", dict: "map[string]interface {}",
}  # fmt: skip


def _whole(value: object) -> int:
    return int(value) if isinstance(value, int | float) else 0


def _one(verb: str, value: object, flags: str, precision: int | None) -> str:
    number = isinstance(value, int | float) and not isinstance(value, bool)
    if isinstance(value, list) and verb not in "svT":
        return "[" + " ".join(_one(verb, item, flags, precision) for item in value) + "]"
    if verb in "sv":
        text = shown(value) if value is not None else "%!s(<nil>)" if verb == "s" else "<nil>"
        return text[:precision] if precision is not None and verb == "s" else text
    if verb == "q":
        return json.dumps(shown(value), ensure_ascii=False)
    if verb == "d" and number:
        return format(_whole(value), "+d" if "+" in flags else " d" if " " in flags else "d")
    if verb in "fFeEgG" and number:
        places = 6 if precision is None else min(precision, 100)
        if verb in "gG" and precision is None:
            return shown(float(value))  # type: ignore[arg-type]
        return format(float(value), f"{'+' if '+' in flags else ''}.{places}{verb}")  # type: ignore[arg-type]
    if verb in "xX":
        if number:
            return format(_whole(value), f"#{verb}" if "#" in flags else verb)
        text = shown(value).encode().hex()
        return text.upper() if verb == "X" else text
    if verb in "ob" and number:
        return format(_whole(value), verb)
    if verb == "c" and number:
        return character(_whole(value))
    if verb == "t" and isinstance(value, bool):
        return shown(value)
    if verb == "T":
        return _TYPES.get(type(value), "struct")
    return f"%!{verb}({shown(value)})"


def sprintf(text: str, values: tuple[object, ...]) -> str:
    """Format ``values`` as ``printf`` does."""
    used = 0

    def take() -> object:
        nonlocal used
        used += 1
        return values[used - 1] if used <= len(values) else None

    def size(given: str | None) -> int | None:
        return _whole(take()) if given == "*" else int(given) if given else None

    def write(match: re.Match[str]) -> str:
        nonlocal used
        if match["verb"] == "%":
            return "%"
        width, precision = size(match["width"]), size(match["precision"])
        if (width or 0) > _MAX_WIDTH:
            message = "a text grows too long"
            raise TemplateError(message)
        if precision is None and "." in match[0]:
            precision = 0
        if match["place"]:  # %[2]s takes the second value, and the next verb the third
            used = max(int(match["place"]), 1) - 1
        if used >= len(values):
            return f"%!{match['verb']}(MISSING)"
        made = _one(match["verb"], take(), match["flags"], precision)
        if width is None or len(made) >= width:
            return made
        if "-" in match["flags"]:
            return made.ljust(width)
        zero = "0" in match["flags"] and match["verb"] not in "svq"
        if zero and made[:1] in "+-":
            return made[0] + made[1:].rjust(width - 1, "0")
        return made.rjust(width, "0" if zero else " ")

    return _VERB.sub(write, text)
