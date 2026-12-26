r"""Characters that escapes such as ``\ud83d``, ``\0`` or ``\U00110000`` make.

An escape can name something that is no character: a number above 10FFFF, or one half of a
character outside Unicode's first plane. Python takes such a half, but no file and no database does,
and PostgreSQL also refuses the character with the number 0. Nothing read from a stack holds one of
them: U+FFFD stands in its place, as it does in Terraform.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Final

__all__ = ["UNSTORABLE", "character", "load_json", "storable"]

UNSTORABLE: Final = re.compile(r"\\(?:0|x00|(?:u|U0000)(?:0000|[dD][89a-fA-F]))|[\0\ud800-\udfff]")
"""Half a character or the character 0, or the escape for one."""

_REPLACEMENT: Final = "\ufffd"


def character(code: int) -> str:
    """Return the character with a number, or U+FFFD when nothing could store it."""
    return chr(code) if 0 < code < 0xD800 or 0xDFFF < code <= 0x10FFFF else _REPLACEMENT


def storable[T](data: T) -> T:
    """Return plain data without characters that nothing could store.

    Two halves of a character that belong together, as JSON writes them, are joined.
    """
    made: T = _storable(data)
    return made


def _storable(data: Any) -> Any:  # noqa: ANN401
    if isinstance(data, str):
        whole = data.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
        return whole.replace("\0", _REPLACEMENT)
    if isinstance(data, dict):
        return {_storable(k): _storable(v) for k, v in data.items()}
    return [_storable(v) for v in data] if isinstance(data, list) else data


def _finite(text: str) -> float | str:
    number = float(text)
    return number if math.isfinite(number) else text


def load_json(text: str, **options: Any) -> Any:  # noqa: ANN401
    """Return what ``json.loads`` does, without characters that nothing could store.

    ``NaN``, ``Infinity`` and a number too large to hold stay the text that is written: they are
    no size or count of anything, and no JSON could hold them again.

    Raises:
        ValueError: The text is not valid JSON.
        RecursionError: It is nested too deeply.
    """
    options = {"parse_float": _finite, "parse_constant": str, **options}
    data = json.loads(text, **options)
    return storable(data) if UNSTORABLE.search(text) else data
