"""The built-in functions of ARM templates and Bicep, by lower-case name."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from stackweight.parsers.azure.evaluator import Builtin
from stackweight.parsers.azure.functions import (
    collections_,
    dates,
    lambdas,
    logic,
    network,
    numbers,
    text,
    uris,
)

__all__ = ["BUILTINS"]


def _collect() -> dict[str, Builtin]:
    out: dict[str, Builtin] = {}
    for module in (text, uris, collections_, lambdas, logic, numbers, dates, network):
        for builtin in module.FUNCTIONS:
            out[builtin.name.lower()] = builtin
    return out


BUILTINS: Final[Mapping[str, Builtin]] = MappingProxyType(_collect())
"""Every function whose result depends only on its arguments."""
