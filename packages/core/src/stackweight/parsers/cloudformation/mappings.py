"""The CloudFormation mapping files, and what to do with types they do not list."""

from __future__ import annotations

import functools
from collections.abc import Mapping
from typing import Any, Final

from stackweight.models.resource import ProviderName
from stackweight.parsers.mapped.build import MappedBuilder, Mappings, load_mappings
from stackweight.parsers.mapped.schema import TypeSpec

__all__ = ["CloudFormationMappings", "TemplateBuilder", "builtin_mappings"]

_REFERENCE: Final = (
    "https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/"
    "aws-template-resource-type-ref.html"
)


class CloudFormationMappings:
    """Looks up AWS types; one no file lists keeps its own name and its settings.

    Such a resource is shown in the graph and reported as having no price, so its cost is
    never quietly missing from the total.
    """

    def __init__(self, mapped: Mappings) -> None:
        """Fall back from ``mapped``."""
        self._mapped = mapped
        self._others: dict[str, tuple[ProviderName, TypeSpec]] = {}

    def get(self, source_type: str) -> tuple[ProviderName, TypeSpec] | None:
        """Return the mapping of a type; ``None`` when it is free or not an AWS type."""
        found = self._mapped.get(source_type)
        if found is not None:
            return found
        if self._mapped.is_free(source_type) or not source_type.startswith("AWS::"):
            return None
        if source_type not in self._others:
            spec = TypeSpec(docs=_REFERENCE, type=source_type, rest=True)
            self._others[source_type] = ("aws", spec)
        return self._others[source_type]

    def is_free(self, source_type: str) -> bool:
        """Whether a type carries no charge and is not kept."""
        return self._mapped.is_free(source_type) or source_type.startswith("Custom::")

    def is_mapped(self, source_type: str) -> bool:
        """Whether a file maps the type."""
        return self._mapped.get(source_type) is not None

    def types(self) -> list[str]:
        """Every mapped type, sorted."""
        return self._mapped.types()


class TemplateBuilder(MappedBuilder):
    """The mapping engine, with what stacks need to know about addresses."""

    def choice_path(self, source_type: str) -> str | None:
        """Return the property a type's canonical type depends on, if it does."""
        found = self.mappings.get(source_type)
        choice = found[1].type_choice if found is not None else None
        return choice.path if choice is not None else None


@functools.cache
def builtin_mappings() -> Mappings:
    """Return the shipped mapping files, loaded once per process."""
    return load_mappings("cloudformation")


def as_mapping(value: Any) -> Mapping[str, Any]:  # noqa: ANN401
    """Return a mapping as it is and anything else as an empty one."""
    return value if isinstance(value, Mapping) else {}
