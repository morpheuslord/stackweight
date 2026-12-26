"""Amounts, counts and lists as people write them.

Apart from the words for resources, so that commands which only list things load fast.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from stackweight.models.parsed_stack import Framework

__all__ = ["FRAMEWORK_NAMES", "count_word", "few", "join", "money", "number", "whole_users"]

FRAMEWORK_NAMES: Final[Mapping[Framework, str]] = {
    "terraform": "Terraform",
    "ansible": "Ansible",
    "cloudformation": "CloudFormation",
    "cdk": "CDK",
    "arm": "Azure ARM",
    "bicep": "Bicep",
    "kubernetes": "Kubernetes",
}


def money(value: Decimal | None, *, signed: bool = False) -> str:
    """Return dollars as people read them: whole above ten, cents below."""
    if value is None:
        return "not priced"
    size = abs(value)
    text = f"{size:,.0f}" if size >= 10 or size == 0 else f"{size:,.2f}"
    if size < Decimal("0.005"):
        return "$0" if size == 0 else "$0.00"
    sign = "-" if value < 0 else "+" if signed and value > 0 else ""
    return f"{sign}${text}"


def number(value: Decimal | float) -> str:
    """Return a quantity with three figures that matter and separators."""
    size = abs(float(value))
    if size >= 100 or size == int(size):
        return f"{float(value):,.0f}"
    return f"{float(value):.3g}"


def join(parts: Iterable[str]) -> str:
    """Join names as a sentence does: ``a, b and c``."""
    listed = list(parts)
    if len(listed) < 2:
        return "".join(listed)
    return f"{', '.join(listed[:-1])} and {listed[-1]}"


def few(names: Sequence[str]) -> str:
    """Join the first three names and count the rest: ``a, b, c and 4 more``."""
    return join(names if len(names) <= 3 else [*names[:3], f"{len(names) - 3} more"])


def count_word(count: int, noun: str) -> str:
    """Return ``1 edit`` or ``3 edits``."""
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def whole_users(value: Decimal | float) -> int:
    """Return how many whole users that is: half a user is none, 863,999.9999999 is 864,000."""
    return math.floor(round(float(value), 6))
