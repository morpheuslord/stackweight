"""Read a packed chart (``.tgz``) in memory, within limits and without writing files."""

from __future__ import annotations

import tarfile
from pathlib import Path
from typing import Final

__all__ = ["unpacked"]

_MAX_PACKED: Final = 20_000_000
_MAX_TOTAL: Final = 60_000_000
_MAX_FILES: Final = 5_000


def unpacked(path: Path) -> dict[str, str] | None:
    """Return the text files of a packed chart by their path inside it.

    ``None`` when it cannot be read or is larger than a chart can be. Links and files that
    are not text are left out.
    """
    out: dict[str, str] = {}
    total = 0
    try:
        if path.stat().st_size > _MAX_PACKED:
            return None
        with tarfile.open(path, "r|gz") as archive:
            for count, member in enumerate(archive):
                total += max(0, member.size)
                if count > _MAX_FILES or total > _MAX_TOTAL:
                    return None
                name = member.name.removeprefix("./")
                _, _, inside = name.partition("/")
                if not member.isreg() or not inside or ".." in Path(inside).parts:
                    continue
                stream = archive.extractfile(member)
                data = stream.read() if stream is not None else b""
                try:
                    out[inside] = data.decode("utf-8-sig")
                except UnicodeDecodeError:
                    continue
    except (OSError, tarfile.TarError, EOFError, ValueError):
        return None
    return out
