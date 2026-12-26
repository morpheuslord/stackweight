"""Read a Kustomize overlay that a person names by its own directory.

``kubectl apply -k overlays/production`` takes the overlay's bases from wherever it names them.
``stackweight estimate overlays/production`` does the same for a directory on this computer.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

from stackweight.ingest.inventory import StackInventory, detect_stack
from stackweight.ingest.kubernetes import KUSTOMIZATION_NAMES, first_document, local_paths
from stackweight.yamlsafe import MAX_YAML_BYTES

__all__ = ["overlay_with_bases"]

_MOST_OVERLAYS: Final = 500


def _kustomization(directory: Path) -> Path | None:
    return next((f for n in KUSTOMIZATION_NAMES if (f := directory / n).is_file()), None)


def overlay_with_bases(directory: Path) -> tuple[Path, StackInventory] | None:
    """Return where to read the Kustomize overlay in ``directory`` from, and what to read.

    An overlay usually takes its bases from directories beside it, which are not part of the
    stack when the overlay itself is the path given. This is only for a directory a person
    named on their own computer, never for an upload, whose files must stay inside it.

    Returns:
        The directory that holds the overlay and everything it uses, and an inventory of the
        overlay alone; ``None`` when ``directory`` is no overlay, holds other code too or uses
        nothing outside itself.
    """
    home = directory.resolve()
    if _kustomization(home) is None:
        return None
    seen: set[Path] = set()
    used: set[Path] = {home}
    waiting = [home]
    files_total = 0
    while waiting and len(seen) < _MOST_OVERLAYS:
        current = waiting.pop()
        file = _kustomization(current)
        if current in seen or file is None:
            continue
        seen.add(current)
        files_total += sum(1 for f in current.iterdir() if f.is_file())
        try:
            data = first_document(file.read_text(encoding="utf-8-sig")[:MAX_YAML_BYTES])
        except (OSError, UnicodeDecodeError):
            continue
        for name in local_paths(data, "resources", "bases", "components"):
            target = Path(os.path.normpath(current / name))
            if target.is_dir():
                used.add(target)
                waiting.append(target)
            elif target.is_file():
                used.add(target.parent)
    if all(path.is_relative_to(home) for path in used):
        return None
    base = Path(os.path.commonpath(used))
    if base == Path(base.anchor) or detect_stack(home).roots.keys() != {"kubernetes"}:
        return None
    found = StackInventory(
        kind="kubernetes",
        roots={"kubernetes": [home.relative_to(base)]},
        files_total=files_total,
    )
    return base, found
