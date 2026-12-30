"""Merge Terraform override files into the primary configuration.

Rules (from Terraform's documentation on override files): a block in an override file
replaces the same-named attributes of the matching block, and each nested block type present
in the override replaces every nested block of that type in the original, written out or made
by ``dynamic``. ``locals`` merge
per local name. Provider blocks match on name and ``alias``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from stackweight.models.parsed_stack import StackWarning

LABELS: Final = "__labels__"
"""The key under which a nested block's body keeps its labels."""

MARKER: Final = "__is_block__"
"""The key that marks the body of a block, next to the value of an argument."""

if TYPE_CHECKING:
    from stackweight.parsers.terraform.loader import RawBlock


def is_override_file(name: str) -> bool:
    """Whether ``name`` is a Terraform override file."""
    stem = name.removesuffix(".json").removesuffix(".tf")
    return stem == "override" or stem.endswith("_override")


def apply_overrides(
    primary: list[RawBlock], overrides: list[RawBlock], warnings: list[StackWarning]
) -> list[RawBlock]:
    """Return ``primary`` with every block in ``overrides`` merged in.

    An override block with no matching original adds an ``override_unmatched`` warning.
    """
    blocks = [b.model_copy(deep=True) for b in primary]
    for over in overrides:
        if over.kind.value == "locals":
            _merge_locals(blocks, over, warnings)
            continue
        target = next((b for b in blocks if _key(b) == _key(over)), None)
        if target is None:
            warnings.append(_unmatched(over))
            continue
        target.body = merge_bodies(target.body, over.body)
    return blocks


def merge_bodies(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    """Return ``base`` with every argument and block type of ``over`` replacing its own."""
    made = {_made_by(spec) for spec in blocks_of(over, "dynamic")}
    merged = {k: v for k, v in base.items() if k not in made and k != "dynamic"}
    merged.update(over)
    kept = [d for d in blocks_of(base, "dynamic") if _made_by(d) not in made | set(over)]
    if kept:
        merged["dynamic"] = [*kept, *blocks_of(over, "dynamic")]
    return merged


def blocks_of(body: dict[str, Any], name: str) -> list[dict[str, Any]]:
    """Return the blocks called ``name``. An argument with that name, ``dynamic = 0``, is none."""
    found = body.get(name)
    if not isinstance(found, list):
        return []
    return [b for b in found if isinstance(b, dict) and b.get(MARKER) is True]


def _made_by(spec: dict[str, Any]) -> object:
    """Return the type of the blocks a ``dynamic`` block makes."""
    return next(iter(spec.get(LABELS) or ()), None)


def _key(block: RawBlock) -> tuple[str, tuple[str, ...], object]:
    alias = block.body.get("alias") if block.kind.value == "provider" else None
    return (block.kind.value, block.labels, alias)


def _merge_locals(blocks: list[RawBlock], over: RawBlock, warnings: list[StackWarning]) -> None:
    for name, value in over.body.items():
        target = next(
            (b for b in blocks if b.kind.value == "locals" and name in b.body),
            None,
        )
        if target is None:
            warnings.append(_unmatched(over, name))
            continue
        target.body = {**target.body, name: value}


def _unmatched(block: RawBlock, local: str | None = None) -> StackWarning:
    what = f"local {local}" if local else " ".join([block.kind.value, *block.labels])
    return StackWarning(
        code="override_unmatched",
        message=f"override has no matching block: {what}",
        origin=block.origin,
    )
