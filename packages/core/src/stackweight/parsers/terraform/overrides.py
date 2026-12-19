"""Merge Terraform override files into the primary configuration.

Rules (from Terraform's documentation on override files): a block in an override file
replaces the same-named attributes of the matching block, and each nested block type present
in the override replaces every nested block of that type in the original. ``locals`` merge
per local name. Provider blocks match on name and ``alias``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from stackweight.models.parsed_stack import StackWarning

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
    """Return ``base`` with every key of ``over`` replacing the same key wholesale."""
    merged = dict(base)
    merged.update(over)
    return merged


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
