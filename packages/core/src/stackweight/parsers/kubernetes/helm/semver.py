"""Versions and the ranges charts test them against (https://github.com/Masterminds/semver)."""

from __future__ import annotations

import re
from typing import Any, Final

from stackweight.parsers.kubernetes.helm.errors import TemplateError

__all__ = ["compare_versions", "meets", "version_parts"]

_VERSION: Final = re.compile(
    r"v?([0-9]{1,18})(?:\.([0-9]{1,18}))?(?:\.([0-9]{1,18}))?"
    r"(?:-([0-9A-Za-z.-]{1,200}))?(?:\+([0-9A-Za-z.-]{1,200}))?"
)
_RULE: Final = re.compile(
    r"(=|!=|<=|>=|=<|=>|<|>|~>|~|\^)?\s*v?([0-9xX*]+)(?:\.([0-9xX*]+))?(?:\.([0-9xX*]+))?"
    r"(?:-([0-9A-Za-z.-]{1,200}))?(?:\+[0-9A-Za-z.-]{1,200})?"
)
_HYPHEN: Final = re.compile(r"\s*(\S+)\s+-\s+(\S+)\s*")
_WILD: Final = frozenset({"x", "X", "*", None})

type Parts = tuple[int, int, int, str, str]


def version_parts(text: str) -> Parts:
    """Return major, minor, patch, pre-release and build of a version."""
    match = _VERSION.fullmatch(text.strip())
    if match is None:
        message = f"{text[:60]!r} is not a version"
        raise TemplateError(message)
    return int(match[1]), int(match[2] or 0), int(match[3] or 0), match[4] or "", match[5] or ""


def _before(text: str) -> tuple[Any, ...]:
    """Return a key that orders pre-releases; a release comes after all of them."""
    if not text:
        return (1,)
    parts = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in text.split("."))
    return (0, parts)


def _key(parts: Parts) -> tuple[Any, ...]:
    return (*parts[:3], _before(parts[3]))


def compare_versions(left: str, right: str) -> int:
    """Return -1, 0 or 1 as ``left`` is before, at or after ``right``."""
    a, b = _key(version_parts(left)), _key(version_parts(right))
    return (a > b) - (a < b)


def _one(rule: str, version: Parts) -> bool:
    match = _RULE.fullmatch(rule.strip())
    if match is None:
        message = f"{rule[:60]!r} is not a version range"
        raise TemplateError(message)
    sign = match[1] or ""
    given = [None if g in _WILD else int(str(g)) for g in match.group(2, 3, 4)]
    before = match[5] or ""
    if version[3] and not before:
        return False  # a pre-release only meets a range that names one
    low = (given[0] or 0, given[1] or 0, given[2] or 0, before, "")
    have, floor = _key(version), _key(low)
    known = next((i for i, g in enumerate(given) if g is None), 3)
    named = low[:known]
    if known == 0:
        return True
    if sign in ("", "=") and known == 3:
        return have == floor
    if sign == "!=":
        return have != floor if known == 3 else version[:known] != named
    if sign == ">":
        return have > floor if known == 3 else version[:known] > named
    if sign == "<":
        return have < floor
    if sign in (">=", "=>"):
        return have >= floor
    if sign in ("<=", "=<"):
        return have <= floor if known == 3 else version[:known] <= named
    if sign == "^":
        first = next((i for i, g in enumerate(low[:3]) if g), known - 1)
        kept = min(first, known - 1) + 1
    elif sign in ("~", "~>"):
        kept = min(known, 2)
    else:
        kept = known
    return have >= floor and version[:kept] == low[:kept]


def meets(wanted: str, version: str) -> bool:
    """Whether ``version`` is in a range such as ``>=1.21-0 <2 || ~3.4``."""
    parts = version_parts(version)
    if len(wanted) > 1000:
        message = "a version range is too long"
        raise TemplateError(message)
    for choice in wanted.split("||"):
        hyphen = _HYPHEN.fullmatch(choice)
        if hyphen is not None:
            choice = f">={hyphen[1]} <={hyphen[2]}"
        rules = re.findall(r"(?:[=!<>~^]+\s*)?[^\s,=!<>~^][^\s,]*", choice)
        if all(_one(rule, parts) for rule in rules):
            return True
    return False
