"""Find the resources a value points at, in the value itself.

An id is known only after apply, but the unknown that stands for it keeps its text,
``${module.net.aws_subnet.private["a"].id}``. The text survives a module's input, a local value,
an output or a ``for_each`` map, where the expression that is left says only ``var.subnet_id``. It
also says which of several resources is meant.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Final

from stackweight.models.values import Unknown
from stackweight.parsers.terraform.hclvalues import HclValue

type KindOf = Callable[[str], str | None]
"""Returns the type of the resource at an address, or ``None`` when there is none."""

AFTER_APPLY: Final = "known after apply: "
_ADDRESS: Final = r'((?:[^"{}\s]|"(?:[^"\\]|\\.)*")+)\.[\w-]+'
_IN_TEXT: Final = re.compile(rf"\$\{{{_ADDRESS}\}}")
_IN_REASON: Final = re.compile(rf"{AFTER_APPLY}{_ADDRESS}")


def pointed_at(value: HclValue) -> list[str]:
    """Return every address that a value holds a reference to, in order."""
    out: dict[str, None] = {}
    for leaf in _leaves(value):
        if not isinstance(leaf, Unknown):
            continue
        found = _IN_TEXT.findall(leaf.text) if leaf.text else []
        if not found:
            found = [m[1] for r in sorted(leaf.reasons) if (m := _IN_REASON.fullmatch(r))]
        out.update(dict.fromkeys(found))
    return list(out)


def only_references(value: HclValue) -> bool:
    """Whether a value is one reference, or a collection of nothing but single references."""
    leaves = list(_leaves(value))
    return bool(leaves) and all(
        isinstance(v, Unknown) and v.text is not None and _IN_TEXT.fullmatch(v.text) for v in leaves
    )


def joined(static: Iterable[str], value: HclValue, kind_of: KindOf) -> list[str]:
    """Return the targets of an argument: those its expression names and those its value has.

    Where the value is nothing but references, it says exactly which are meant: of the
    ``aws_subnet`` resources that ``local.subnet_ids["a"]`` may stand for, only one is left.
    """
    found = [a for a in pointed_at(value) if kind_of(a) is not None]
    kinds = {kind_of(a) for a in found} if only_references(value) else set()
    kept = [a for a in static if a in found or kind_of(a) not in kinds]
    return list(dict.fromkeys([*kept, *found]))


def _leaves(value: HclValue) -> Iterable[HclValue]:
    if isinstance(value, list):
        for item in value:
            yield from _leaves(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _leaves(item)
    else:
        yield value
