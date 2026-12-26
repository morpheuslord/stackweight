"""Safe extraction of uploaded zip archives.

Every uploaded archive is hostile until proven otherwise. The extractor:

- rejects absolute paths, drive letters, ``..`` segments and any path that resolves outside
  the extraction root (zip slip), whether or not the entry would be written;
- rejects archives with too many entries, encrypted entries, or entries whose real
  decompressed size breaks the total size or per-entry compression ratio limits. Sizes are
  counted while streaming; header sizes only serve as an early check and are never trusted;
- skips symlinks, special files, nested archives, undecodable names, name collisions and
  every file the parsers cannot use, and records each skip;
- writes only regular files with default permissions, never creating links or directories
  from entry metadata.
"""

from __future__ import annotations

import copy
import errno
import io
import re
import shutil
import stat
import struct
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO, Literal

from pydantic import BaseModel, ConfigDict

from stackweight.errors import StackweightError
from stackweight.ingest.limits import DEFAULT_ARCHIVE_LIMITS, ArchiveLimits

ALLOWED_SUFFIXES: frozenset[str] = frozenset(
    {
        ".tf",
        ".tf.json",
        ".tfvars",
        ".tfvars.json",
        ".yml",
        ".yaml",
        ".json",
        ".ini",
        ".cfg",
        ".template",
        ".bicep",
        ".bicepparam",
        ".tpl",
        ".toml",
        ".hcl",
        ".gotmpl",
    }
)
"""File name endings the parsers read. Matched case-insensitively."""

EXTENSIONLESS_DIRS: frozenset[str] = frozenset(
    {"inventory", "inventories", "environments", "group_vars", "host_vars"}
)
"""Directories under which files without an extension are kept (Ansible inventories and vars)."""
EXTENSIONLESS_NAMES: frozenset[str] = frozenset({"Kustomization", ".helmignore"})
"""Files without a known extension that are kept anywhere."""

_ARCHIVE_SUFFIXES = (
    ".zip", ".tar", ".tgz", ".tbz", ".tbz2", ".txz", ".tzst", ".gz", ".bz2", ".xz", ".zst",
    ".lz", ".lz4", ".lzma", ".7z", ".rar", ".jar", ".war", ".ear", ".whl", ".egg", ".apk",
    ".cab", ".cpio", ".iso",
)  # fmt: skip
_ARCHIVE_MAGIC = (
    b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08",  # zip
    b"\x1f\x8b",  # gzip
    b"\xfd7zXZ\x00",  # xz
    b"7z\xbc\xaf\x27\x1c",  # 7z
    b"Rar!\x1a\x07",  # rar
    b"\x28\xb5\x2f\xfd",  # zstd
    b"\x04\x22\x4d\x18",  # lz4
    b"LZIP",  # lzip
)  # fmt: skip
_BZIP2_MAGIC = re.compile(rb"BZh[1-9](1AY&SY|\x17rE8P\x90)")
_TAR_MAGIC = (b"ustar\x00", b"ustar ")
_TAR_MAGIC_OFFSET = 257

_DRIVE = re.compile(r"^[A-Za-z]:")
_CHUNK = 64 * 1024
_UNBOUNDED_SIZE = 1 << 62
_SUPPORTED_COMPRESSION = frozenset({zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})

_FLAG_ENCRYPTED = 0x0001
_FLAG_STRONG_ENCRYPTION = 0x0040
_FLAG_UTF8 = 0x0800
_FLAG_MASKED_HEADERS = 0x2000
_ENCRYPTION_FLAGS = _FLAG_ENCRYPTED | _FLAG_STRONG_ENCRYPTION | _FLAG_MASKED_HEADERS

type RejectReason = Literal[
    "path_traversal", "too_many_entries", "too_large", "ratio", "encrypted", "not_a_zip"
]
type SkipReason = Literal[
    "symlink", "not_allowed", "nested_archive", "undecodable_name", "duplicate"
]


class SkippedEntry(BaseModel):
    """An archive entry that was counted but not written.

    Attributes:
        name: The entry name as stored, with control characters escaped and undecodable
            bytes replaced, safe to show and log.
        reason: Why the entry was not written. ``duplicate`` covers entries whose path
            collides with an earlier entry (same path, same path ignoring case or Unicode
            normalisation, or a file where a directory is needed). ``not_allowed`` also
            covers special files and names too long for the filesystem.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    reason: SkipReason


class ExtractionResult(BaseModel):
    """What an extraction wrote and skipped.

    Attributes:
        root: The resolved extraction root.
        written: Paths written, relative to ``root``, in archive order.
        skipped: Entries counted but not written.
        files_total: File entries in the archive (directories excluded), written or not.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    root: Path
    written: list[Path]
    skipped: list[SkippedEntry]
    files_total: int


class ArchiveRejected(StackweightError):
    """The archive breaks a safety rule and nothing from it may be used.

    Attributes:
        reason: The rule that was broken. ``not_a_zip`` also covers corrupt archives
            (bad checksums, sizes that differ from the headers, unsupported compression
            on a file that would be written).
    """

    def __init__(self, reason: RejectReason, detail: str) -> None:
        """Build the error.

        Args:
            reason: The rule that was broken.
            detail: A short explanation that names no file contents.
        """
        super().__init__(f"archive rejected ({reason}): {detail}")
        self.reason: RejectReason = reason


@dataclass(frozen=True, slots=True)
class _Planned:
    info: zipfile.ZipInfo
    rel: PurePosixPath
    shown: str


def extract_archive(
    archive: Path, dest: Path, limits: ArchiveLimits = DEFAULT_ARCHIVE_LIMITS
) -> ExtractionResult:
    """Extract the usable files of a zip archive under ``dest``.

    Args:
        archive: The uploaded zip file.
        dest: The extraction root. Created when missing; must be empty when present.
        limits: Entry count, size and ratio limits.

    Returns:
        The written paths (relative to the root), the skipped entries and the file count.

    Raises:
        ArchiveRejected: The archive breaks a rule in design section 5.3. Anything already
            written is removed first.
        FileExistsError: ``dest`` exists and is not an empty directory.
        OSError: Reading the archive or writing the files failed for reasons outside the
            archive's content.
    """
    created = _prepare_root(dest)
    root = dest.resolve()
    try:
        with archive.open("rb") as handle:
            return _Extractor(handle, root, limits).run()
    except BaseException:
        _clear(root, remove_root=created)
        raise


def _prepare_root(dest: Path) -> bool:
    if dest.exists():
        if not dest.is_dir() or any(dest.iterdir()):
            msg = f"extraction root must be an empty directory: {dest}"
            raise FileExistsError(msg)
        return False
    dest.mkdir(parents=True)
    return True


def _clear(root: Path, *, remove_root: bool) -> None:
    # The extractor never creates links, so removing the tree cannot reach outside it.
    if remove_root:
        shutil.rmtree(root, ignore_errors=True)
        return
    for child in root.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)


class _Extractor:
    def __init__(self, handle: IO[bytes], root: Path, limits: ArchiveLimits) -> None:
        self._handle = handle
        self._root = root
        self._limits = limits
        self._written: list[Path] = []
        self._skipped: list[SkippedEntry] = []
        self._files = 0
        self._total = 0
        self._taken_files: set[str] = set()
        self._taken_dirs: set[str] = set()

    def run(self) -> ExtractionResult:
        try:
            zf = zipfile.ZipFile(self._handle)
        except (
            zipfile.BadZipFile,
            NotImplementedError,
            UnicodeDecodeError,
            ValueError,
            struct.error,
            OSError,
        ) as e:
            raise ArchiveRejected("not_a_zip", f"cannot read zip directory ({e})") from e
        with zf:
            infos = zf.infolist()
            if len(infos) > self._limits.max_entries:
                detail = f"{len(infos)} entries, limit {self._limits.max_entries}"
                raise ArchiveRejected("too_many_entries", detail)
            if any(info.flag_bits & _ENCRYPTION_FLAGS for info in infos):
                raise ArchiveRejected("encrypted", "the archive holds encrypted entries")
            size = self._handle.seek(0, io.SEEK_END)
            if any(not 0 <= i.header_offset < size or i.compress_size > size for i in infos):
                raise ArchiveRejected("not_a_zip", "an entry points outside the archive")
            plan = [p for info in infos if (p := self._classify(info)) is not None]
            self._check_headers(plan)
            for item in plan:
                self._extract(zf, item)
        return ExtractionResult(
            root=self._root, written=self._written, skipped=self._skipped, files_total=self._files
        )

    def _skip(self, name: str, reason: SkipReason) -> None:
        self._skipped.append(SkippedEntry(name=name, reason=reason))

    def _classify(self, info: zipfile.ZipInfo) -> _Planned | None:
        name, decodable = _decode_name(info)
        normalised = name.replace("\\", "/")
        is_dir = normalised.endswith("/")
        rel = _relative_path(normalised, allow_empty=is_dir)
        if is_dir:
            return None
        self._files += 1
        shown = _display(name)
        if not decodable or _has_control_chars(name):
            self._skip(shown, "undecodable_name")
            return None
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode):
            self._skip(shown, "symlink")
            return None
        if stat.S_IFMT(mode) not in (0, stat.S_IFREG):
            self._skip(shown, "not_allowed")
            return None
        lower = rel.name.lower()
        if lower.endswith(_ARCHIVE_SUFFIXES):
            self._skip(shown, "nested_archive")
            return None
        if not _is_allowed(rel):
            self._skip(shown, "not_allowed")
            return None
        if not self._claim(rel):
            self._skip(shown, "duplicate")
            return None
        if not (self._root / rel).resolve().is_relative_to(self._root):  # pragma: no cover
            # Unreachable while the root holds only what this extractor wrote; kept as a guard.
            raise ArchiveRejected("path_traversal", f"entry resolves outside the root: {shown}")
        return _Planned(info=info, rel=rel, shown=shown)

    def _claim(self, rel: PurePosixPath) -> bool:
        key = _collision_key(rel)
        parents = [_collision_key(p) for p in rel.parents if p.parts]
        if key in self._taken_files or key in self._taken_dirs:
            return False
        if any(p in self._taken_files for p in parents):
            return False
        self._taken_files.add(key)
        self._taken_dirs.update(parents)
        return True

    def _check_headers(self, plan: list[_Planned]) -> None:
        """Reject early on header sizes; the streamed counts below remain the real check."""
        declared = sum(item.info.file_size for item in plan)
        if declared > self._limits.max_extracted_bytes:
            detail = f"declared size {declared} exceeds {self._limits.max_extracted_bytes} bytes"
            raise ArchiveRejected("too_large", detail)
        for item in plan:
            if item.info.file_size > self._ratio_cap(item.info):
                raise ArchiveRejected("ratio", f"declared ratio too high: {item.rel}")

    def _ratio_cap(self, info: zipfile.ZipInfo) -> int:
        return self._limits.max_compression_ratio * max(info.compress_size, 1)

    def _count(self, item: _Planned, entry_bytes: int, chunk: int) -> None:
        self._total += chunk
        if self._total > self._limits.max_extracted_bytes:
            detail = f"more than {self._limits.max_extracted_bytes} bytes when extracted"
            raise ArchiveRejected("too_large", detail)
        if entry_bytes > self._ratio_cap(item.info):
            limit = self._limits.max_compression_ratio
            raise ArchiveRejected("ratio", f"compression ratio above {limit}: {item.rel}")

    def _extract(self, zf: zipfile.ZipFile, item: _Planned) -> None:
        info = item.info
        if info.compress_type not in _SUPPORTED_COMPRESSION:
            detail = f"unsupported compression method {info.compress_type}: {item.rel}"
            raise ArchiveRejected("not_a_zip", detail)
        # Read past the declared size so a lying header cannot hide data; the limits bound it.
        reader = copy.copy(info)
        reader.file_size = _UNBOUNDED_SIZE
        target = self._root.joinpath(*item.rel.parts)
        size = 0
        try:
            with zf.open(reader) as src:
                chunk = src.read(_CHUNK)
                size += len(chunk)
                self._count(item, size, len(chunk))
                if _looks_like_archive(chunk):
                    self._skip(item.shown, "nested_archive")
                    return
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    out = target.open("xb")
                except OSError as e:
                    if e.errno != errno.ENAMETOOLONG:
                        raise
                    self._skip(item.shown, "not_allowed")
                    return
                with out:
                    while chunk:
                        out.write(chunk)
                        chunk = src.read(_CHUNK)
                        size += len(chunk)
                        self._count(item, size, len(chunk))
        except (
            zipfile.BadZipFile,
            NotImplementedError,
            UnicodeDecodeError,
            zlib.error,
            EOFError,
        ) as e:
            raise ArchiveRejected("not_a_zip", f"corrupt entry {item.rel} ({e})") from e
        if size != info.file_size:
            detail = f"entry {item.rel} holds {size} bytes, header says {info.file_size}"
            raise ArchiveRejected("not_a_zip", detail)
        self._written.append(Path(*item.rel.parts))


def _decode_name(info: zipfile.ZipInfo) -> tuple[str, bool]:
    """Return the entry name and whether its bytes were valid UTF-8.

    Names without the UTF-8 flag are decoded by ``zipfile`` as CP437; the original bytes are
    recovered and must be UTF-8 (ASCII included). Other legacy encodings are not guessed.
    """
    if info.flag_bits & _FLAG_UTF8:
        return info.orig_filename, True
    raw = info.orig_filename.encode("cp437")
    try:
        return raw.decode("utf-8"), True
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace"), False


def _relative_path(normalised: str, *, allow_empty: bool) -> PurePosixPath:
    shown = _display(normalised)
    if normalised.startswith("/") or _DRIVE.match(normalised):
        raise ArchiveRejected("path_traversal", f"absolute path: {shown}")
    parts = [p for p in normalised.split("/") if p not in ("", ".")]
    if ".." in parts:
        raise ArchiveRejected("path_traversal", f"parent directory segment: {shown}")
    if not parts and not allow_empty:
        raise ArchiveRejected("path_traversal", f"entry names the root itself: {shown}")
    return PurePosixPath(*parts)


def _is_allowed(rel: PurePosixPath) -> bool:
    lower = rel.name.lower()
    if lower.endswith(tuple(ALLOWED_SUFFIXES)):
        return True
    if rel.name in EXTENSIONLESS_NAMES:
        return True
    return "." not in rel.name and any(part in EXTENSIONLESS_DIRS for part in rel.parts[:-1])


def _looks_like_archive(head: bytes) -> bool:
    if head.startswith(_ARCHIVE_MAGIC) or _BZIP2_MAGIC.match(head):
        return True
    tar_tag = head[_TAR_MAGIC_OFFSET : _TAR_MAGIC_OFFSET + 6]
    return tar_tag in _TAR_MAGIC


def _collision_key(rel: PurePosixPath) -> str:
    """Key under which two paths would land on the same file on common filesystems."""
    return unicodedata.normalize("NFC", rel.as_posix()).casefold()


def _has_control_chars(name: str) -> bool:
    return any(unicodedata.category(c) == "Cc" for c in name)


def _display(name: str) -> str:
    return "".join(f"\\x{ord(c):02x}" if unicodedata.category(c) == "Cc" else c for c in name)
