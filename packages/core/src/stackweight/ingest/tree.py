"""The files of a stack as the finders see them."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Final

__all__ = ["MAX_TEMPLATE_BYTES", "Tree", "loose_text"]

MAX_TEMPLATE_BYTES: Final = 5 * 1024 * 1024
"""Largest template a finder reads."""


_UTF_16_MARKS: Final = (b"\xff\xfe", b"\xfe\xff")


def loose_text(raw: bytes) -> str:
    """Return the text of a file in whatever encoding it seems to have, to tell what it is."""
    if raw[:2] in _UTF_16_MARKS:
        return raw.decode("utf-16", errors="replace")
    if b"\0" in raw[:200]:
        raw = raw.replace(b"\0", b"")  # UTF-16 without its mark
    return raw.decode("utf-8-sig", errors="replace")


class Tree:
    """The regular files of a stack, with a size limit on what is read and claims on files."""

    def __init__(self, base: Path) -> None:
        """Start an empty tree rooted at ``base``."""
        self.base = base
        self._files: list[Path] = []
        self._known: set[Path] = set()
        self._packed: list[Path] | None = None
        self._claimed: set[Path] = set()
        self._texts: dict[Path, str | None] = {}

    def add(self, files: Iterable[Path]) -> None:
        """Add regular files, given as absolute paths."""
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
        """Return a file's text; ``None`` when there is none, it is too large or not text."""
        if path not in self._known:
            return None
        if path not in self._texts:
            full = self.base / path
            text: str | None = None
            if full.stat().st_size <= MAX_TEMPLATE_BYTES:
                raw = full.read_bytes()
                try:
                    text = raw.decode("utf-16" if raw[:2] in _UTF_16_MARKS else "utf-8-sig")
                except UnicodeDecodeError:
                    text = None
                if text is not None and "\0" in text:  # UTF-16 without its mark, or no text
                    text = None
            self._texts[path] = text
        return self._texts[path]
