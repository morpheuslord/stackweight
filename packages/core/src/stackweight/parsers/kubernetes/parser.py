"""``KubernetesParser``: turn manifests, an overlay or a chart into a ``ParsedStack``."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from stackweight.ingest.finders import Tree
from stackweight.ingest.inventory import walk_files
from stackweight.ingest.kubernetes import Discovery, discover
from stackweight.models.parsed_stack import (
    SCHEMA_VERSION,
    InventoryStats,
    ParsedStack,
    StackWarning,
)
from stackweight.parsers.base import ParseOptions, RootParse
from stackweight.parsers.kubernetes.build import build
from stackweight.parsers.kubernetes.helm import ChartValues, render_chart
from stackweight.parsers.kubernetes.kustomize import build_overlay
from stackweight.parsers.kubernetes.objects import MAX_OBJECTS, ObjectSet, objects_in
from stackweight.version import __version__

__all__ = ["KubernetesParser"]

_MAX_WARNINGS: Final = 50


def _utc_now() -> datetime:
    return datetime.now(UTC)


class KubernetesParser:
    """Parses Kubernetes objects without a cluster, ``kubectl``, ``kustomize`` or ``helm``.

    A file or object that cannot be read costs only itself and leaves a warning.
    """

    kind = "kubernetes"

    def __init__(self, *, clock: Callable[[], datetime] = _utc_now) -> None:
        """Create a parser whose scans are dated by ``clock``."""
        self.clock = clock
        self._found: tuple[Path, Tree, Discovery] | None = None

    def parse(self, root: Path, options: ParseOptions) -> ParsedStack:
        """Parse the root in ``root``; no file outside it is read."""
        return self.parse_root_with_files(root, root, options).stack

    def parse_root_with_files(
        self, root_dir: Path, stack_root: Path, options: ParseOptions
    ) -> RootParse:
        """Parse the chart, overlay or plain manifests rooted at ``root_dir``.

        Args:
            root_dir: The root directory.
            stack_root: The stack; nothing outside it is read.
            options: Values files and overrides for charts.
        """
        base = stack_root.resolve()
        root = root_dir.resolve().relative_to(base)
        tree, found = self._discovery(base)
        objects = ObjectSet()
        if root in found.helm:
            objects.merge(render_chart(tree, root, chart_values(options)))
        if root in found.kustomize:
            objects.merge(build_overlay(tree, root))
        if root in found.plain:
            objects.merge(_manifests(tree, found.plain[root]))
        for file in found.skipped:
            if file.parent == root:
                message = f"{file.as_posix()} is not listed in the kustomization; not used"
                objects.warn("kustomize_unused_file", message, file.as_posix())
        return self._assemble(objects)

    def _discovery(self, base: Path) -> tuple[Tree, Discovery]:
        """Return what the stack holds; the last answer is kept while its roots are parsed."""
        if self._found is None or self._found[0] != base:
            tree = Tree(base)
            for directory, files in walk_files(base):
                tree.add(directory, files)
            self._found = (base, tree, discover(tree))
        return self._found[1], self._found[2]

    def _assemble(self, objects: ObjectSet) -> RootParse:
        if len(objects.objects) > MAX_OBJECTS:
            objects.warn(
                "kubernetes_too_many",
                f"only the first {MAX_OBJECTS} of {len(objects.objects)} objects were read",
            )
            del objects.objects[MAX_OBJECTS:]
        built = build(objects)
        warnings = _shortened([*objects.warnings, *built.warnings])
        parsed = len(objects.files)
        stack = ParsedStack(
            schema_version=SCHEMA_VERSION,
            tool_version=__version__,
            stack_kind="kubernetes",
            frameworks=["kubernetes"],
            created_at=self.clock(),
            resources=sorted(built.resources, key=lambda r: r.address),
            edges=built.edges,
            unknowns=built.unknowns,
            inventory=InventoryStats(files_total=parsed, files_parsed=parsed, files_skipped=0),
            warnings=warnings,
        )
        return RootParse(stack, frozenset(objects.files))


def _shortened(warnings: list[StackWarning]) -> list[StackWarning]:
    """Keep the first warnings of each sort; a folder of broken files would hide the rest."""
    counts: Counter[str] = Counter()
    kept: list[StackWarning] = []
    for warning in warnings:
        counts[warning.code] += 1
        if counts[warning.code] <= _MAX_WARNINGS:
            kept.append(warning)
    for code, count in counts.items():
        if count > _MAX_WARNINGS:
            message = f"{count - _MAX_WARNINGS} more warnings like the last one of this kind"
            kept.append(StackWarning(code=code, message=message))
    return kept


def chart_values(options: ParseOptions) -> ChartValues:
    """Return the values files and settings among a parse's options."""
    return ChartValues(
        files=[f for f in options.var_files if f.name.lower().endswith((".yaml", ".yml"))],
        settings=dict(options.var_overrides),
    )


def _manifests(tree: Tree, files: list[Path]) -> ObjectSet:
    found = ObjectSet()
    for file in files:
        text = tree.text(file)
        if text is not None:
            found.merge(objects_in(text, file.as_posix()))
    return found
