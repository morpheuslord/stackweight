"""The values an evaluated template holds besides plain data.

A value that only the deployment decides is an
:class:`~stackweight.models.values.Unknown` whose text says where it goes:
``${aws_s3_bucket.Media.arn}/*``. The access map and the graph read that text, and the price
engine sees from the ``${`` that the value is not a plain one, so every unknown made here
has a text.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any, Final

from stackweight.models.values import Unknown, first_unknown
from stackweight.parsers.mapped.build import AFTER_APPLY

__all__ = [
    "HIDDEN_TEXT",
    "MAX_TEXT",
    "NO_VALUE",
    "UNKNOWN_TEXT",
    "Hidden",
    "deployed",
    "document_text",
    "find_unknown",
    "joined",
    "missing_parameters",
    "no_parameter",
    "plain",
    "text_of",
    "unknown",
]

NO_VALUE: Final = object()
"""``AWS::NoValue``: the property or list item that holds it is left out."""

UNKNOWN_TEXT: Final = "${unknown}"
HIDDEN_TEXT: Final = "***"
"""What is shown for the value of a parameter with ``NoEcho``."""

MAX_TEXT: Final = 1_000_000
"""Longest string a function may build."""

_MISSING: Final = re.compile(r"parameter ([A-Za-z0-9:]+) has no value")


class Hidden(str):
    """The value of a ``NoEcho`` parameter: it reads as ``***`` everywhere it is used.

    ``real`` is only for conditions, which may compare it; ``None`` when no value was given.
    """

    real: object

    def __new__(cls, real: object = None) -> Hidden:
        """Hide ``real``."""
        made = super().__new__(cls, HIDDEN_TEXT)
        made.real = real
        return made


def unknown(reason: str, text: str = UNKNOWN_TEXT) -> Unknown:
    """Return an unknown with one reason and the text that stands for it."""
    return Unknown(frozenset({reason}), text=text)


def no_parameter(name: str, note: str = "") -> Unknown:
    """Return the value of a parameter nobody gave; ``note`` says more, such as its choices."""
    return unknown(f"parameter {name} has no value{note}", f"${{param.{name}}}")


def deployed(what: str, text: str) -> Unknown:
    """Return a value AWS only decides while deploying, such as the account id."""
    return unknown(f"{AFTER_APPLY}{what}", text)


def missing_parameters(value: Unknown) -> list[str]:
    """Return the parameters without a value that an unknown comes from."""
    return sorted({m for reason in value.reasons for m in _MISSING.findall(reason)})


def find_unknown(value: Any) -> Unknown | None:  # noqa: ANN401
    """Return every unknown inside a value as one, or ``None``."""
    if isinstance(value, Unknown):
        return value
    if isinstance(value, Mapping):
        return first_unknown(*(find_unknown(v) for v in value.values()))
    if isinstance(value, list):
        return first_unknown(*(find_unknown(v) for v in value))
    return None


def text_of(value: Any) -> str | Unknown:  # noqa: ANN401
    """Return a value as CloudFormation writes it into a string."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str | Unknown):
        return value
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, list):
        return joined([text_of(v) for v in value], ",")
    return "" if value is None else document_text(value)


def joined(pieces: Iterable[str | Unknown], delimiter: str = "") -> str | Unknown:
    """Join strings; when one is unknown, so is the result, with every text in its place."""
    found = list(pieces)
    text = delimiter.join(p if isinstance(p, str) else p.text or UNKNOWN_TEXT for p in found)
    missing = first_unknown(*found)
    if len(text) > MAX_TEXT:
        return unknown(f"text longer than {MAX_TEXT} characters")
    return text if missing is None else Unknown(missing.reasons, text=text)


def plain(value: Any) -> Any:  # noqa: ANN401
    """Return a value with the text of each unknown in its place."""
    if isinstance(value, Unknown):
        return value.text or UNKNOWN_TEXT
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value


def document_text(value: Any) -> str | Unknown:  # noqa: ANN401
    """Return a value as JSON text, unknown when a part of it is."""
    text = json.dumps(plain(value), separators=(",", ":"), ensure_ascii=False, default=str)
    missing = find_unknown(value)
    if len(text) > MAX_TEXT:
        return unknown(f"text longer than {MAX_TEXT} characters")
    return text if missing is None else Unknown(missing.reasons, text=text)
