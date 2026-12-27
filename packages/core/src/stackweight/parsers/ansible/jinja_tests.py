"""Ansible's Jinja tests (``x is version('1.9', '>=')``), reimplemented for the sandbox.

A run that goes well is assumed, since that is what is estimated: a registered result has
succeeded and has not failed. Whether a task changed something or was skipped is not known.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from operator import eq, ge, gt, le, lt, ne
from typing import Any, Final

import regex

from stackweight.parsers.ansible.filters import REGEX_TIMEOUT_SECONDS, FilterBlocked, regex_flags

__all__ = ["ANSIBLE_TESTS", "RESULT_TESTS"]

RESULT_TESTS: Final[dict[str, bool]] = {
    "failed": False,
    "failure": False,
    "unreachable": False,
    "timedout": False,
    "success": True,
    "succeeded": True,
    "successful": True,
    "reachable": True,
    "finished": True,
    "started": True,
}
"""What is said of any registered result, known or not."""

_OPERATORS: Final[dict[str, Callable[[Any, Any], bool]]] = {
    **dict.fromkeys(("==", "=", "eq"), eq),
    **dict.fromkeys(("!=", "<>", "ne"), ne),
    **dict.fromkeys(("<", "lt"), lt),
    **dict.fromkeys(("<=", "le"), le),
    **dict.fromkeys((">", "gt"), gt),
    **dict.fromkeys((">=", "ge"), ge),
}
_VERSION_PARTS: Final = re.compile(r"\d+|[a-z]+|[^\da-z.]+")
_TRUE: Final = frozenset({"y", "yes", "on", "1", "true", "t", "1.0"})
_FALSE: Final = frozenset({"n", "no", "off", "0", "false", "f", "0.0"})


def _regex(kind: str) -> Callable[..., bool]:
    def test(
        value: object, pattern: str = "", ignorecase: bool = False, multiline: bool = False
    ) -> bool:
        try:
            compiled = regex.compile(str(pattern), regex_flags(ignorecase, multiline))
            found = getattr(compiled, kind)(str(value), timeout=REGEX_TIMEOUT_SECONDS)
        except TimeoutError:
            msg = "regular expression took too long"
            raise FilterBlocked(msg) from None
        return found is not None

    return test


def _any_regex(
    value: object,
    pattern: str = "",
    ignorecase: bool = False,
    multiline: bool = False,
    match_type: str = "search",
) -> bool:
    kind = match_type if match_type in ("match", "fullmatch") else "search"
    return _regex(kind)(value, pattern, ignorecase, multiline)


def _parts(version: object) -> list[int | str]:
    found = _VERSION_PARTS.findall(str(version))
    return [int(part) if part.isdigit() else part for part in found]


def _version(
    value: object,
    version: object,
    operator: str = "eq",
    strict: object = None,
    version_type: object = None,
) -> bool:
    """Compare versions as Ansible does by default: numbers by value, words by letter."""
    exact = strict or version_type not in (None, "loose")
    if exact and re.search(r"[^\d.]", f"{value}{version}"):
        msg = f"version_type {version_type or 'strict'} is only read for plain numbers"
        raise ValueError(msg)
    return _OPERATORS[operator](_parts(value), _parts(version))


def _truthy(value: object, convert_bool: bool = False) -> bool:
    text = str(value).strip().lower()
    if convert_bool and text in _TRUE | _FALSE:
        return text in _TRUE
    return bool(value)


def _within(a: Iterable[Any], b: Iterable[Any]) -> bool:
    other = list(b)
    return all(item in other for item in a)


ANSIBLE_TESTS: Final[dict[str, Callable[..., bool]]] = {
    "match": _regex("match"),
    "search": _regex("search"),
    "regex": _any_regex,
    "version": _version,
    "version_compare": _version,
    "subset": _within,
    "issubset": _within,
    "superset": lambda whole, part: _within(part, whole),
    "issuperset": lambda whole, part: _within(part, whole),
    "contains": lambda value, item: item in value,
    "any": any,
    "all": all,
    "truthy": _truthy,
    "falsy": lambda value, convert_bool=False: not _truthy(value, convert_bool),
}
"""Tests reimplemented from Ansible, by name."""
