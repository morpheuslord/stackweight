"""Find the directory of each module call, inside the stack only.

Local sources (``./`` and ``../``) resolve against the calling module's directory. Registry,
git and other remote sources resolve through ``.terraform/modules/modules.json`` (written by
``terraform init``) when the upload includes it; otherwise the call becomes
``Unknown("module source not included: <source>")``. Every resolved directory, symlinks
followed, must stay inside the stack root.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from stackweight.models.parsed_stack import StackWarning
from stackweight.models.values import Origin, Unknown

OUTSIDE_STACK: Final = "module source outside stack"
"""What the reason starts with when a module is in a folder that was not read."""
MANIFEST = Path(".terraform") / "modules" / "modules.json"
_LOCAL_PREFIXES = ("./", "../", ".\\", "..\\")


def module_key(call_names: Sequence[str]) -> str:
    """Return the ``modules.json`` key for a chain of module call names (``app.db``)."""
    return ".".join(call_names)


class ModuleResolver:
    """Resolves module sources to directories inside the stack."""

    def __init__(self, root: Path, module_root: Path | None = None) -> None:
        """Create a resolver.

        Args:
            root: the stack root; no module may resolve outside it.
            module_root: the root module directory holding ``.terraform``; defaults to
                ``root``.
        """
        self.root = root.resolve()
        self.module_root = (module_root or root).resolve()
        self._manifest = self._read_manifest()

    def _read_manifest(self) -> dict[str, str]:
        path = self.module_root / MANIFEST
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            return {}
        entries = data.get("Modules", []) if isinstance(data, dict) else []
        out: dict[str, str] = {}
        for entry in entries:
            if isinstance(entry, dict):
                key, directory = entry.get("Key"), entry.get("Dir")
                if isinstance(key, str) and isinstance(directory, str):
                    out[key] = directory
        return out

    def resolve(self, source: str, calling_dir: Path, key: str) -> Path | Unknown:
        """Return the directory of the module, or ``Unknown`` with the reason.

        Args:
            source: the ``source`` argument of the module call.
            calling_dir: directory of the module that makes the call.
            key: the call's ``modules.json`` key (see :func:`module_key`).
        """
        if source.startswith(_LOCAL_PREFIXES):
            return self._inside(calling_dir / source.replace("\\", "/"), source)
        directory = self._manifest.get(key)
        if directory is None:
            return Unknown.of(f"module source not included: {source}")
        return self._inside(self.module_root / directory, source)

    def _inside(self, candidate: Path, source: str) -> Path | Unknown:
        resolved = candidate.resolve()
        if not resolved.is_relative_to(self.root):
            return Unknown.of(f"{OUTSIDE_STACK}: {source}")
        if not resolved.is_dir():
            return Unknown.of(f"module source not included: {source}")
        return resolved

    def check_cycle(
        self, path: Path, call_stack: Sequence[Path], origin: Origin | None
    ) -> StackWarning | None:
        """Return a ``module_cycle`` warning when ``path`` is already being evaluated."""
        resolved = path.resolve()
        if all(p.resolve() != resolved for p in call_stack):
            return None
        shown = resolved.relative_to(self.root).as_posix() if resolved != self.root else "."
        return StackWarning(
            code="module_cycle",
            message=f"module {shown} calls itself through its own module calls",
            origin=origin,
        )
