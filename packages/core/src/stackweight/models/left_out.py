"""What the code of a stack asks for that is in no figure, because it was not read or not known.

A parser that cannot read a file, find a module or place a resource type goes on and warns. The
warning alone is easy to miss, and a total that lacks a server looks like any other total. So the
warnings that mean something is missing are listed here, and every estimate carries them.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from stackweight.models.parsed_stack import StackWarning

__all__ = ["LeftOut", "leaves_out", "left_out"]

_NOT_READ: Final = frozenset(
    {
        "ansible_file_unreadable",
        "ansible_yaml_error",
        "azure_template_limit",
        "azure_template_not_read",
        "bicep_syntax",
        "cdk_manifest_unreadable",
        "cdk_not_synthesised",
        "hcl_syntax",
        "json_syntax",
        "kubernetes_document",
        "template_unreadable",
        "unreadable_file",
    }
)
"""A file, or a part of one, was not read. Several of these about one file count once."""
_NOT_COUNTED: Final = frozenset(
    {
        "ansible_import_skipped",
        "ansible_module_not_mapped",
        "ansible_not_parsed",
        "ansible_play_key",
        "ansible_role_missing",
        "ansible_role_skipped",
        "ansible_tasks_missing",
        "azure_linked_template",
        "azure_module_not_in_stack",
        "azure_module_not_read",
        "declared_twice",
        "helm_left_out",
        "included_file_missing",
        "kubernetes_object",
        "kubernetes_too_many",
        "kustomize_left_out",
        "link_not_followed",
        "macro_not_run",
        "module_cycle",
        "module_missing",
        "modules_not_read",
        "nested_template_missing",
        "nested_template_skipped",
        "resource_key_unknown",
        "resource_without_type",
        "stack_set_targets",
        "template_missing",
        "too_many_resources",
        "too_many_stacks",
        "unsupported_provider",
        "unsupported_resource_type",
    }
)
"""Something the code names was not found, or is of a sort this version does not know."""


class LeftOut(BaseModel):
    """One thing the code asks for that is not in the total.

    Attributes:
        what: Its short name, such as ``module network`` or ``digitalocean_droplet``.
        count: How many of them there are.
        reason: Why it is missing and what to do about it.
        file: The file that asks for it, when that is known.
        line: The line in that file.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    what: str
    count: int = Field(default=1, ge=1)
    reason: str
    file: str | None = None
    line: int | None = None

    @property
    def name(self) -> str:
        """Its short name, with how many there are: ``digitalocean_droplet (3)``."""
        return self.what if self.count == 1 else f"{self.what} ({self.count})"

    @property
    def said(self) -> str:
        """The reason, with the place in the code in front."""
        if self.file is None:
            return self.reason
        place = self.file if self.line is None else f"{self.file}:{self.line}"
        return f"{place}: {self.reason}"


def leaves_out(warning: StackWarning) -> bool:
    """Whether the warning means that something is missing from every figure."""
    return warning.code in _NOT_READ or warning.code in _NOT_COUNTED


def left_out(warnings: Iterable[StackWarning]) -> list[LeftOut]:
    """Return what the warnings of a stack say is missing, in the order they come."""
    out: list[LeftOut] = []
    unread: set[tuple[str | None, str | None]] = set()
    for warning in warnings:
        if not leaves_out(warning):
            continue
        origin = warning.origin
        file = origin.file if origin is not None else None
        if warning.code in _NOT_READ and file is not None:
            if (warning.deployment, file) in unread:
                continue
            unread.add((warning.deployment, file))
        out.append(
            LeftOut(
                what=warning.what or (f"part of {file}" if file else warning.message),
                count=warning.count,
                # Some parsers name the file themselves.
                reason=warning.message.removeprefix(f"{file}: ") if file else warning.message,
                file=file,
                line=origin.line if origin is not None else None,
            )
        )
    return out
