"""File access confined to the stack directory, and the clock-based functions.

``file``, ``fileexists`` and ``templatefile`` are evaluated by the evaluator itself because
they need the scope: as in Terraform, relative paths resolve against the root module
directory (``path.cwd``), so ``file("${path.module}/x")`` works from any module. This module
holds the sandbox they read through. ``uuid`` and ``timestamp`` return values marked as assumed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from stackweight.models.values import Unknown
from stackweight.parsers.terraform.fnbase import HclFunction, arity
from stackweight.parsers.terraform.hclvalues import Assumed, HclValue

FILE_FUNCTIONS = frozenset({"file", "fileexists", "templatefile"})
MAX_FILE_BYTES = 10 * 1024 * 1024
UUID_PLACEHOLDER = "00000000-0000-0000-0000-000000000000"


class Sandbox:
    """Reads files only inside ``root``; anything else is ``Unknown("path outside stack")``."""

    def __init__(self, root: Path) -> None:
        """Confine reads to ``root``."""
        self.root = root.resolve()
        self.texts: set[str] = set()
        """The text of every file read, which may hold a secret."""

    def resolve(self, path: str, base: Path) -> Path | Unknown:
        """Resolve ``path`` against ``base`` and check it stays inside the root.

        Symlinks are resolved before the check, so a link pointing outside is rejected.
        """
        candidate = (base / path).resolve()
        if not candidate.is_relative_to(self.root):
            return Unknown.of("path outside stack")
        return candidate

    def read_text(self, path: str, base: Path) -> str | Unknown:
        """Return the UTF-8 text of the file, or ``Unknown`` with the reason it cannot be read."""
        target = self.resolve(path, base)
        if isinstance(target, Unknown):
            return target
        if not target.is_file():
            return Unknown.of(f"file not included in stack: {path}")
        if target.stat().st_size > MAX_FILE_BYTES:
            return Unknown.of(f"file too large to read: {path}")
        try:
            text = target.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return Unknown.of(f"file is not UTF-8 text: {path}")
        self.texts.add(text)
        return text

    def exists(self, path: str, base: Path) -> bool | Unknown:
        """Whether the file exists inside the root."""
        target = self.resolve(path, base)
        if isinstance(target, Unknown):
            return target
        return target.is_file()


def clock_functions(scan_time: datetime) -> list[HclFunction]:
    """Return ``uuid`` and ``timestamp``, both marked as assumed values."""
    stamp = scan_time.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def uuid(*args: HclValue) -> HclValue:
        arity("uuid", args, 0)
        return Assumed(UUID_PLACEHOLDER, "uuid() changes on every run; a placeholder is used")

    def timestamp(*args: HclValue) -> HclValue:
        arity("timestamp", args, 0)
        return Assumed(stamp, "timestamp() is taken as the scan time")

    return [HclFunction("uuid", uuid), HclFunction("timestamp", timestamp)]
