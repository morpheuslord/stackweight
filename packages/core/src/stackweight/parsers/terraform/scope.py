"""Names visible to an expression while a Terraform module is evaluated."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from stackweight.models.values import Source
from stackweight.parsers.terraform.hclvalues import HclValue


@dataclass(frozen=True, slots=True)
class Provenance:
    """Where a named value came from: its sources, the variables it read and any assumptions.

    The evaluator merges the provenance of every ``var.*``, ``local.*``, ``module.*``,
    ``data.*`` and resource it reads, so an attribute knows it came from a variable even
    through a chain of locals.
    """

    sources: frozenset[Source] = frozenset()
    variables: frozenset[str] = frozenset()
    assumptions: frozenset[str] = frozenset()

    def merge(self, other: Provenance) -> Provenance:
        """Return the union of both provenances."""
        return Provenance(
            self.sources | other.sources,
            self.variables | other.variables,
            self.assumptions | other.assumptions,
        )


@dataclass(frozen=True, slots=True)
class Scope:
    """The evaluation context of one module instance.

    Attributes:
        var: input variable values by name.
        local: local values by name.
        resources: resource values by type, then name. A value is an object for a single
            instance, a list for ``count`` and a map for ``for_each``.
        data: data source values by type, then name.
        module: module call outputs by call name.
        each: ``each.key`` and ``each.value`` inside a ``for_each`` instance.
        count: ``count.index`` inside a ``count`` instance.
        path: ``path.module``, ``path.root`` and ``path.cwd``.
        terraform: ``terraform.workspace``.
        names: extra bindings such as for-expression variables and dynamic block iterators.
        provenance: provenance per reference key (``var.x``, ``local.y``, ``aws_vpc.main``).
        self_value: ``self`` inside provisioner and connection blocks.
    """

    var: Mapping[str, HclValue] = field(default_factory=dict)
    local: Mapping[str, HclValue] = field(default_factory=dict)
    resources: Mapping[str, dict[str, HclValue]] = field(default_factory=dict)
    data: Mapping[str, dict[str, HclValue]] = field(default_factory=dict)
    module: Mapping[str, HclValue] = field(default_factory=dict)
    each: Mapping[str, HclValue] | None = None
    count: Mapping[str, HclValue] | None = None
    path: Mapping[str, HclValue] = field(default_factory=dict)
    terraform: Mapping[str, HclValue] = field(default_factory=dict)
    names: Mapping[str, HclValue] = field(default_factory=dict)
    provenance: Mapping[str, Provenance] = field(default_factory=dict)
    self_value: HclValue = None

    def child(
        self,
        *,
        count: Mapping[str, HclValue] | None = None,
        each: Mapping[str, HclValue] | None = None,
        **names: HclValue,
    ) -> Scope:
        """Return a scope with extra bindings.

        ``count`` and ``each`` replace those fields when given; any other keyword binds a
        name, as a for-expression variable or a dynamic block iterator would.
        """
        scope = self.with_names(names) if names else self
        return replace(
            scope,
            count=self.count if count is None else count,
            each=self.each if each is None else each,
        )

    def with_names(self, names: Mapping[str, HclValue]) -> Scope:
        """Return a scope where ``names`` are bound as plain identifiers."""
        return replace(self, names={**self.names, **names})
