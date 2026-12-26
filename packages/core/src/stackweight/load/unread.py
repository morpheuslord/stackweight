"""The usage figures of a load definition that change nothing in a scanned stack."""

from __future__ import annotations

from collections.abc import Iterator

from stackweight.catalog import Catalog
from stackweight.estimate.usage_keys import unknown_keys
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.schema import Diagnostic
from stackweight.load.targets import ResourceGraph, resolve_target

__all__ = ["unread_usage"]


def unread_usage(
    defs: CompiledDefinitions, graph: ResourceGraph, catalog: Catalog
) -> Iterator[Diagnostic]:
    """Yield a warning for each ``usage`` figure that no charge of its resources reads."""
    for j, (target, figures) in enumerate(defs.usage):
        found = [
            dict(unknown_keys(a, figures, graph.resources[a], catalog))
            for a in resolve_target(target, graph.resources)
        ]
        for key in figures:
            if found and all(key in unread for unread in found):
                path = f"usage[{j}].figures.{key}"
                yield Diagnostic(level="warning", path=path, message=found[0][key])
