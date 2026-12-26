"""Read parameter values that arrive as text into the type a template declares."""

from __future__ import annotations

import json
from typing import Any

from stackweight.characters import load_json
from stackweight.parsers.azure.blanks import EvalError

__all__ = ["as_type"]


def as_type(value: Any, type_: str, name: str) -> Any:  # noqa: ANN401
    """Return ``value`` as the declared type.

    Values from the command line and the app arrive as text, so ``"3"`` is a number for a
    parameter of type ``int``. A value that already fits, or that is unknown, stays as it is.

    Raises:
        EvalError: When text cannot be read as the type.
    """
    if not isinstance(value, str) or type_ == "string":
        return value
    text = value.strip()
    match type_:
        case "int":
            try:
                return int(text[:32])
            except ValueError:
                raise EvalError(f"parameter {name} needs a whole number") from None
        case "bool":
            if text.lower() in ("true", "false"):
                return text.lower() == "true"
            raise EvalError(f"parameter {name} needs true or false")
        case "array" | "object" if text.startswith(("[", "{")):
            try:
                return load_json(text)
            except (json.JSONDecodeError, RecursionError):
                raise EvalError(f"parameter {name} is not valid JSON") from None
    return value
