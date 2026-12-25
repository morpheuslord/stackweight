"""Read and edit the source files of an uploaded scan, from its kept archive.

The archive is always read through the core safe extractor into a fresh temporary directory,
so the files seen here are exactly the files the parser would read: paths that escape the
archive, links, nested archives and files the parsers do not use never appear. Nothing read
here is run or parsed; an edited set of files becomes a new zip that goes through the normal
upload pipeline (safe extraction, parse limits) like any other upload.
"""

from __future__ import annotations

import shutil
import tempfile
import unicodedata
import zipfile
import zlib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

from stackweight.ingest.archive import (
    ALLOWED_SUFFIXES,
    EXTENSIONLESS_DIRS,
    EXTENSIONLESS_NAMES,
    extract_archive,
)

EDITABLE_FILE_BYTES: Final = 1_048_576
"""Largest file shown and edited as text (1 MiB); larger files are kept as they are."""
MAX_PATH_CHARS: Final = 400
"""Longest file path a revision may name."""
MAX_SEGMENT_CHARS: Final = 255
"""Longest single file or directory name."""
MAX_REVISION_FILES: Final = 5000
"""Most files one revision may hold."""
STORE_RATIO: Final = 50
"""Entries that would compress more than this are stored, so the extractor's ratio limit
(200 by default) can never refuse a revision for being too compressible."""


class SourcePathError(ValueError):
    """A path a client sent is not a safe, usable source file path."""


class SourceFileMissing(KeyError):
    """The path names no file of the scan."""


class RevisionTooLarge(ValueError):
    """The edited archive would pass the upload size limit."""

    def __init__(self, limit: int) -> None:
        """Keep the limit for the problem's details."""
        super().__init__(f"the revision is larger than {limit} bytes")
        self.limit = limit


@dataclass(frozen=True, slots=True)
class SourceFile:
    """One file of a scan, as the parser would read it.

    Attributes:
        path: Path inside the archive, with ``/`` separators.
        size: Size in bytes.
        editable: Small enough and valid UTF-8, so it can be shown and edited as text.
    """

    path: str
    size: int
    editable: bool


def is_parser_file(path: PurePosixPath) -> bool:
    """Whether the parsers read a file at ``path`` (the extractor keeps only these)."""
    lower = path.name.lower()
    if lower.endswith(tuple(ALLOWED_SUFFIXES)):
        return True
    if path.name in EXTENSIONLESS_NAMES:
        return True
    return "." not in path.name and any(part in EXTENSIONLESS_DIRS for part in path.parts[:-1])


def check_path(raw: str) -> str:
    """Return ``raw`` as a normalised relative POSIX path, or refuse it.

    Raises:
        SourcePathError: The path is empty, absolute, too long, has ``..``, a backslash, a
            control character or an empty segment, or names a file the parsers do not read.
    """
    if not raw or len(raw) > MAX_PATH_CHARS:
        raise SourcePathError("the path is empty or too long")
    if "\\" in raw or any(unicodedata.category(c) in ("Cc", "Cf") for c in raw):
        raise SourcePathError("the path holds a backslash or a control character")
    if raw.startswith("/") or (len(raw) > 1 and raw[1] == ":"):
        raise SourcePathError("the path must be relative")
    parts = raw.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise SourcePathError("the path has an empty, '.' or '..' segment")
    if any(len(p) > MAX_SEGMENT_CHARS for p in parts):
        raise SourcePathError("a name in the path is too long")
    path = PurePosixPath(*parts)
    if not is_parser_file(path):
        raise SourcePathError(
            "the parsers do not read this kind of file; use .tf, .tfvars, .yml, .yaml, .json, "
            ".ini or .cfg, or a file under inventory, group_vars or host_vars"
        )
    return path.as_posix()


def _key(path: str) -> str:
    """Key under which two paths land on the same file (as the extractor compares them)."""
    return unicodedata.normalize("NFC", path).casefold()


@contextmanager
def _extracted(archive: Path) -> Iterator[tuple[Path, list[str]]]:
    """Extract ``archive`` safely into a temporary directory, removed afterwards."""
    work = Path(tempfile.mkdtemp(prefix="sw-sources-"))
    try:
        result = extract_archive(archive, work / "stack")
        yield result.root, sorted(p.as_posix() for p in result.written)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _editable(file: Path, size: int) -> bool:
    if size > EDITABLE_FILE_BYTES:
        return False
    try:
        file.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def list_sources(archive: Path) -> list[SourceFile]:
    """Return the files of ``archive`` the parser would read, sorted by path.

    Raises:
        ArchiveRejected: The archive breaks a safety rule.
        OSError: The archive cannot be read.
    """
    with _extracted(archive) as (root, paths):
        out = []
        for rel in paths:
            file = root / rel
            size = file.stat().st_size
            out.append(SourceFile(path=rel, size=size, editable=_editable(file, size)))
        return out


def read_source(archive: Path, path: str) -> str:
    """Return one editable file of ``archive`` as text.

    Raises:
        SourcePathError: The path is not safe, or the file is too large or not UTF-8 text.
        SourceFileMissing: The archive has no such file.
        ArchiveRejected: The archive breaks a safety rule.
    """
    wanted = check_path(path)
    with _extracted(archive) as (root, paths):
        if wanted not in paths:
            raise SourceFileMissing(wanted)
        file = root / wanted
        size = file.stat().st_size
        if not _editable(file, size):
            raise SourcePathError("the file is too large or is not UTF-8 text")
        return file.read_bytes().decode("utf-8")


def read_sources(archive: Path) -> dict[str, str]:
    """Return the text of every editable file of ``archive`` by path.

    Files that are too large or not UTF-8 text are left out.

    Raises:
        ArchiveRejected: The archive breaks a safety rule.
        OSError: The archive cannot be read.
    """
    with _extracted(archive) as (root, paths):
        return {
            rel: (root / rel).read_bytes().decode("utf-8")
            for rel in paths
            if _editable(root / rel, (root / rel).stat().st_size)
        }


def write_sources(files: Mapping[str, str], out: Path, max_bytes: int) -> None:
    """Write files an agent sent as a zip at ``out``, like the archive of a kept upload.

    Raises:
        SourcePathError: A path is not safe, two paths are the same file or there are too many.
        RevisionTooLarge: The archive would pass ``max_bytes``.
    """
    checked = {check_path(raw): text for raw, text in files.items()}
    if len({_key(p) for p in checked}) != len(files):
        raise SourcePathError("two paths name the same file; paths ignore case")
    if len(checked) > MAX_REVISION_FILES:
        raise SourcePathError(f"a push may hold at most {MAX_REVISION_FILES} files")
    _write(out, {name: checked[name].encode("utf-8") for name in sorted(checked)}, max_bytes)


def _write(out: Path, files: Mapping[str, bytes | Path], max_bytes: int) -> None:
    """Write a zip at a new path; it is removed again on any failure."""
    handle = out.open("xb")
    try:
        with handle, zipfile.ZipFile(handle, "w") as zf:
            for name, content in files.items():
                data = content.read_bytes() if isinstance(content, Path) else content
                info = zipfile.ZipInfo(name, date_time=(2000, 1, 1, 0, 0, 0))
                info.external_attr = 0o100644 << 16
                zf.writestr(info, data, compress_type=_compress_type(data))
                if handle.tell() > max_bytes:
                    raise RevisionTooLarge(max_bytes)
        if out.stat().st_size > max_bytes:
            raise RevisionTooLarge(max_bytes)
    except BaseException:
        out.unlink(missing_ok=True)
        raise


def _compress_type(data: bytes) -> int:
    if len(data) < 1024:
        return zipfile.ZIP_STORED
    packed = len(zlib.compress(data, 6))
    return zipfile.ZIP_STORED if len(data) > STORE_RATIO * max(packed, 1) else zipfile.ZIP_DEFLATED


def build_revision(
    archive: Path,
    changes: Mapping[str, str],
    deleted: frozenset[str],
    out: Path,
    max_bytes: int,
) -> list[str]:
    """Write a new zip at ``out``: the files of ``archive`` with ``changes`` and ``deleted``.

    ``changes`` maps checked paths to new text (new paths add files). Unchanged files are
    copied byte for byte. ``out`` is created exclusively and removed again on any failure.

    Returns:
        The paths in the new archive, sorted.

    Raises:
        SourcePathError: A deleted path names no file, a new file collides with another one
            ignoring case, or nothing would be left.
        RevisionTooLarge: The new archive would pass ``max_bytes``.
        ArchiveRejected: The original archive breaks a safety rule.
    """
    with _extracted(archive) as (root, paths):
        existing = {_key(p): p for p in paths}
        for gone in deleted:
            if gone not in paths:
                raise SourcePathError(f"there is no file {gone} to delete")
        kept = {p: root / p for p in paths if p not in deleted and p not in changes}
        for path in changes:
            same = existing.get(_key(path))
            if same is not None and same != path and same not in deleted:
                raise SourcePathError(f"{path} collides with {same}; paths ignore case")
        names = sorted({*kept, *changes})
        if not names:
            raise SourcePathError("the revision would hold no files")
        if len(names) > MAX_REVISION_FILES:
            raise SourcePathError(f"a revision may hold at most {MAX_REVISION_FILES} files")
        content = {n: changes[n].encode("utf-8") if n in changes else kept[n] for n in names}
        _write(out, content, max_bytes)
        return names
