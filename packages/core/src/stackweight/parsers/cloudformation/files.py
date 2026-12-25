"""Find the local files a template names: nested templates and included fragments.

A template names them by a path before ``aws cloudformation package`` runs and by an S3 URL
after it, or when they are uploaded by hand. A path is looked up from the template's
directory; for a URL, the longest ending of its path that is a file of the stack is taken,
when only one file fits. Nothing outside the stack is ever read.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from functools import cached_property
from pathlib import Path, PurePosixPath
from typing import Final

from stackweight.models.values import Unknown
from stackweight.parsers.cloudformation.values import plain

__all__ = ["StackFiles"]

_SKIPPED: Final = frozenset({".git", ".hg", ".svn", "node_modules"})
_SCHEME: Final = re.compile(r"^[a-z0-9]+://[^/]*", re.IGNORECASE)
_UNKNOWN: Final = re.compile(r"\$\{[^{}]*\}")


class StackFiles:
    """The regular files under a stack root, looked up by path or by the end of a URL."""

    def __init__(self, root: Path) -> None:
        """Look files up under ``root``; the listing is read when it is first needed."""
        self.root = root

    @cached_property
    def _by_name(self) -> dict[str, list[PurePosixPath]]:
        found: dict[str, list[PurePosixPath]] = {}
        for directory, names, files in os.walk(self.root):
            names[:] = sorted(n for n in names if n not in _SKIPPED)
            here = Path(directory)
            for name in sorted(files):
                if not (here / name).is_symlink():
                    rel = PurePosixPath((here / name).relative_to(self.root).as_posix())
                    found.setdefault(name, []).append(rel)
        return found

    def local(self, path: Path) -> Path | None:
        """Return ``path`` when it is a regular file inside the stack."""
        resolved = Path(os.path.normpath(path))
        try:
            inside = resolved.resolve().is_relative_to(self.root)
            found = inside and resolved.is_relative_to(self.root) and resolved.is_file()
        except (OSError, ValueError):  # a name no file system takes: a NUL, or 5,000 letters
            return None
        return resolved if found else None

    def find(self, location: str | Unknown, directory: Path) -> Path | None:
        """Return the file a template in ``directory`` names as ``location``, or ``None``."""
        text = str(plain(location)).strip()
        if not text:
            return None
        if not _SCHEME.match(text) and "${" not in text:
            found = self.local(directory / text)
            if found is not None:
                return found
        path = _SCHEME.sub("", text).split("?", 1)[0]
        return self._by_ending(path, directory)

    def _by_ending(self, path: str, directory: Path) -> Path | None:
        # What follows the last unknown part is known: "${Bucket}/network/${Name}/vpc.yaml".
        known = _UNKNOWN.split(path)[-1] if "${" in path else path
        partial = known != path and not known.startswith("/")
        parts = [p for p in known.split("/") if p not in ("", ".", "..")]
        if partial and len(parts) > 1:
            parts = parts[1:]
        if not parts or (partial and len(parts) == 1 and not _whole_name(path, parts[0])):
            return None
        same_name = self._by_name.get(parts[-1], [])
        for start in range(len(parts)):
            ending = tuple(parts[start:])
            fits = [f for f in same_name if f.parts[-len(ending) :] == ending]
            if len(fits) == 1:
                return self.root / fits[0]
            if fits:
                return self._nearest(fits, directory)
        return None

    def _nearest(self, fits: Iterable[PurePosixPath], directory: Path) -> Path | None:
        """Of several files with one name, return the one beside or below the template."""
        here = [self.root / f for f in fits if (self.root / f).is_relative_to(directory)]
        return here[0] if len(here) == 1 else None


def _whole_name(path: str, name: str) -> bool:
    """Whether a file name follows a prefix that ends in a separator, by convention.

    ``${S3KeyPrefix}vpc.yaml`` holds the slash in the parameter, so the name is whole.
    """
    return path.endswith(f"}}{name}") and "." in name
