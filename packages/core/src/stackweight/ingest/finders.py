"""Finders for the frameworks besides Terraform and Ansible: where each one's roots are.

A finder gets the :class:`Tree` of a stack and returns its roots. Finders run in the order of
:data:`FINDERS`, and one can claim files so that later finders leave them alone: the templates
that CDK writes to ``cdk.out`` belong to the CDK app and are not CloudFormation roots of
their own.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Final

from stackweight.models.parsed_stack import Framework

__all__ = ["FINDERS", "MAX_TEMPLATE_BYTES", "Finder", "Tree"]

MAX_TEMPLATE_BYTES: Final = 5 * 1024 * 1024
"""Largest template a finder reads."""


class Tree:
    """The regular files of a stack, with a size limit on what is read and claims on files."""

    def __init__(self, base: Path) -> None:
        """Start an empty tree rooted at ``base``."""
        self.base = base
        self._files: list[Path] = []
        self._known: set[Path] = set()
        self._claimed: set[Path] = set()
        self._packed: list[Path] | None = None
        self._texts: dict[Path, str | None] = {}

    def add(self, directory: Path, files: Iterable[Path]) -> None:
        """Add the regular files of ``directory``, given as absolute paths."""
        found = [f.relative_to(self.base) for f in files]
        self._files.extend(found)
        self._known.update(found)

    def files(self, *suffixes: str) -> Iterator[Path]:
        """Yield unclaimed files, relative to the base, whose name ends with a suffix."""
        for path in self._files:
            if path not in self._claimed and (not suffixes or path.name.endswith(suffixes)):
                yield path

    def every(self) -> list[Path]:
        """Return every file, claimed or not, relative to the base."""
        return list(self._files)

    def packed(self, directory: Path) -> list[Path]:
        """Return the packed charts directly in ``directory``."""
        if self._packed is None:
            self._packed = [f for f in self._files if f.name.endswith(".tgz")]
        return sorted(f for f in self._packed if f.parent == directory)

    def claim(self, paths: Iterable[Path]) -> None:
        """Keep later finders away from ``paths``."""
        self._claimed.update(paths)

    def text(self, path: Path) -> str | None:
        """Return a file's text; ``None`` when there is none, it is too large or not UTF-8."""
        if path not in self._known:
            return None
        if path not in self._texts:
            full = self.base / path
            text: str | None = None
            if full.stat().st_size <= MAX_TEMPLATE_BYTES:
                try:
                    text = full.read_text(encoding="utf-8-sig")
                except UnicodeDecodeError:
                    text = None
            self._texts[path] = text
        return self._texts[path]


type Finder = Callable[[Tree], list[Path]]


def _kubernetes(tree: Tree) -> list[Path]:
    from stackweight.ingest.kubernetes import find_kubernetes  # it needs Tree from this module

    return find_kubernetes(tree)


FINDERS: Final[tuple[tuple[Framework, Finder], ...]] = (("kubernetes", _kubernetes),)
"""Each framework's finder, in the order they run."""
