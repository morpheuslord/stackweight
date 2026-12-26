"""Files that look like infrastructure code and that no finder can recognise.

A template saved as UTF-16, a manifest over the size limit or a link to a file elsewhere is not a
root of anything, so no parser ever sees it and none can say that its resources are missing. These
are found here by their name, their first bytes and what their text holds when it is read loosely.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Final

from stackweight.ingest.inventory import SKIPPED_DIRS
from stackweight.ingest.kubernetes import looks_like_kubernetes
from stackweight.ingest.tree import MAX_TEMPLATE_BYTES, loose_text
from stackweight.models.parsed_stack import StackWarning
from stackweight.models.values import Origin

__all__ = ["LINK_CODE", "UNREADABLE_CODE", "unread_files"]

LINK_CODE: Final = "link_not_followed"
UNREADABLE_CODE: Final = "unreadable_file"

_VALUES: Final = (".auto.tfvars", ".auto.tfvars.json")
_CODE: Final = (".tf", ".tf.json", *_VALUES, ".yaml", ".yml", ".template", ".tpl")
_AZURE: Final = (".bicep", ".bicepparam")
_NAMES: Final = ("Kustomization", "terraform.tfvars")
_DATA: Final = (".json", ".jsonc")
_NOT_SOURCE: Final = frozenset({"node_modules", "site-packages", ".venv", "venv", ".terraform"})
_LOOKS: Final = re.compile(
    r"AWSTemplateFormatVersion|[\"']?Type[\"']?\s*:\s*[\"']?AWS::|deploymentTemplate\.json"
    r"|^(?:-\s+|\s+)(?:hosts|(?:ansible\.builtin\.)?import_playbook)\s*:",
    re.MULTILINE | re.IGNORECASE,
)
_ZEROS: Final = 0.3
"""Share of zero bytes above which text is UTF-16 without a mark."""


def unread_files(base: Path) -> list[StackWarning]:
    """Return one warning for each file below ``base`` that every finder has to pass over.

    A parser may still read such a file when another one names it; the caller leaves those out.
    """
    return [w for path in _entries(base) if (w := _warning(base, path)) is not None]


def _entries(base: Path) -> Iterator[Path]:
    """Yield files and links that can hold code, sorted, without following links."""
    skipped = SKIPPED_DIRS | _NOT_SOURCE
    for dirpath, dirnames, filenames in os.walk(base):
        directory = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if d not in skipped)
        yield from (directory / d for d in dirnames if (directory / d).is_symlink())
        for name in sorted(filenames):
            if name.endswith((*_CODE, *_AZURE, *_DATA)) or name in _NAMES:
                yield directory / name


def _warning(base: Path, path: Path) -> StackWarning | None:
    file = path.relative_to(base).as_posix()
    if path.is_symlink():
        return _link(base, path, file)
    if not path.is_file():
        return None
    why = _why(path)
    if why is None:
        return None
    message = f"{file} was not read: {why}"
    return StackWarning(code=UNREADABLE_CODE, message=message, origin=Origin(file=file))


def _link(base: Path, path: Path, file: str) -> StackWarning | None:
    inside = path.resolve().is_relative_to(base)
    # What it leads to is read where it is; only a file that a folder needs is missing here.
    if inside and path.exists() and (path.is_dir() or path.name.endswith(_DATA)):
        return None
    message = (
        f"{file} is a link{'' if inside else ' out of the stack'}, and links are not followed. "
        "Put the file itself there to have it counted"
    )
    return StackWarning(code=LINK_CODE, message=message, origin=Origin(file=file), what=file)


def _why(path: Path) -> str | None:
    """Return why a file cannot be read, when it is code by its name or by what it holds."""
    large = path.stat().st_size > MAX_TEMPLATE_BYTES
    with path.open("rb") as stream:
        raw = stream.read(MAX_TEMPLATE_BYTES)
    if large:
        text = raw.decode("utf-8", errors="ignore")
        size = MAX_TEMPLATE_BYTES // (1024 * 1024)
        return f"it is larger than {size} MiB. Split it" if _holds_code(path, text) else None
    try:
        raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = loose_text(raw)
    else:
        if b"\0" not in raw:
            return None
        text = loose_text(raw)
    if path.name.endswith(_DATA) and not _holds_code(path, text):
        return None
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or raw.count(b"\0") > len(raw) * _ZEROS:
        return "it is saved as UTF-16. Save it as UTF-8"
    return "it is not UTF-8 text. Save it as UTF-8"


def _holds_code(path: Path, text: str) -> bool:
    if path.name.endswith(_AZURE) or _LOOKS.search(text):
        return True
    return looks_like_kubernetes(text, is_json=path.suffix == ".json")
