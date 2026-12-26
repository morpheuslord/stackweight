"""Price snapshot files: gzip-compressed JSON Lines with a verified header.

Layout: the first line is a :class:`SnapshotHeader`; every following line is one
:class:`~stackweight.pricing.fetchers.base.PriceRow`. Each row is written as compact JSON
with sorted keys, so the same rows always give the same bytes. ``sha256_of_rows`` is the
SHA-256 of every row line (including its newline) in file order.

Release snapshots and air-gapped imports use these files, and an import may come from
outside, so :func:`read_snapshot` treats the file as untrusted: line lengths are capped, every
row is validated, and the hash and row count are checked once the rows have been read.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import tempfile
import zlib
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from stackweight.pricing.errors import SnapshotCorrupt
from stackweight.pricing.fetchers.base import PriceRow

__all__ = [
    "MAX_LINE_BYTES",
    "SnapshotCorrupt",
    "SnapshotHeader",
    "read_row_lines",
    "read_snapshot",
    "write_snapshot",
]

MAX_LINE_BYTES: Final = 1 << 20
"""The longest line accepted when reading a snapshot (1 MiB)."""


class SnapshotHeader(BaseModel):
    """The first line of a snapshot file."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    format_version: Literal[1] = 1
    provider: str
    source: str
    created_at: datetime
    row_count: int
    sha256_of_rows: str


def _row_line(row: PriceRow) -> bytes:
    data = row.model_dump(mode="json")
    return (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode()


def write_snapshot(
    rows: Iterable[PriceRow],
    path: Path,
    *,
    provider: str,
    source: str,
    created_at: datetime | None = None,
) -> SnapshotHeader:
    """Write ``rows`` to a snapshot file at ``path``, replacing it only once complete.

    Rows are streamed to a temporary file next to ``path`` while the hash is computed, then
    the header and rows are written to a second temporary file that is moved into place.

    Args:
        rows: The rows, all for ``provider``.
        path: Where to write, usually ending in ``.jsonl.gz``.
        provider: ``aws``, ``azure`` or ``gcp``.
        source: Where the rows came from, such as ``aws-bulk-api``.
        created_at: The creation time; now (UTC) when omitted.

    Returns:
        The header written.

    Raises:
        ValueError: When a row belongs to another provider.
    """
    digest = hashlib.sha256()
    count = 0
    directory = path.parent
    with tempfile.TemporaryFile(dir=directory) as body:
        for row in rows:
            if row.provider != provider:
                msg = f"row for {row.provider!r} in a {provider!r} snapshot"
                raise ValueError(msg)
            line = _row_line(row)
            digest.update(line)
            body.write(line)
            count += 1
        header = SnapshotHeader(
            provider=provider,
            source=source,
            created_at=created_at or datetime.now(UTC),
            row_count=count,
            sha256_of_rows=digest.hexdigest(),
        )
        body.seek(0)
        fd, tmp_name = tempfile.mkstemp(dir=directory, prefix=f".{path.name}.", suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz:
                gz.write((header.model_dump_json() + "\n").encode())
                while chunk := body.read(1 << 16):
                    gz.write(chunk)
            tmp.replace(path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    return header


def _read_line(stream: gzip.GzipFile, name: str) -> bytes:
    line = stream.readline(MAX_LINE_BYTES + 1)
    if len(line) > MAX_LINE_BYTES:
        msg = f"{name} has a line longer than {MAX_LINE_BYTES} bytes"
        raise SnapshotCorrupt(msg)
    return line


def read_snapshot(path: Path) -> tuple[SnapshotHeader, Iterator[PriceRow]]:
    """Open a snapshot file and return its header and a row iterator.

    The iterator validates each row as it goes. After the last row it checks the row count
    and the hash, so a caller must consume it fully, and should treat the rows as provisional
    (for example, insert them in a transaction) until it has.

    Args:
        path: The snapshot file.

    Returns:
        The header, and an iterator over the rows.

    Raises:
        SnapshotCorrupt: When the header cannot be read. The iterator raises it for a bad row,
            a row for another provider, a row count or hash mismatch, or a damaged gzip stream.
    """
    stream = gzip.open(path, "rb")  # noqa: SIM115 - closed by the row iterator
    try:
        header = SnapshotHeader.model_validate_json(_read_line(stream, path.name))
    except (ValidationError, OSError, EOFError, zlib.error, SnapshotCorrupt) as exc:
        stream.close()
        msg = f"{path.name} does not start with a valid snapshot header"
        raise SnapshotCorrupt(msg) from exc
    return header, _rows(stream, header, path.name)


def _rows(stream: gzip.GzipFile, header: SnapshotHeader, name: str) -> Iterator[PriceRow]:
    digest = hashlib.sha256()
    count = 0
    with stream:
        try:
            while line := _read_line(stream, name):
                digest.update(line)
                count += 1
                if count > header.row_count:
                    msg = f"{name} has more rows than its header's {header.row_count}"
                    raise SnapshotCorrupt(msg)
                try:
                    row = PriceRow.model_validate_json(line)
                except ValidationError as exc:
                    msg = f"{name} row {count} is not a valid price row"
                    raise SnapshotCorrupt(msg) from exc
                if row.provider != header.provider:
                    msg = f"{name} row {count} is for {row.provider}, not {header.provider}"
                    raise SnapshotCorrupt(msg)
                yield row
        except (OSError, EOFError, zlib.error) as exc:
            msg = f"{name} is damaged: {type(exc).__name__}"
            raise SnapshotCorrupt(msg) from exc
    if count != header.row_count:
        msg = f"{name} has {count} rows; its header says {header.row_count}"
        raise SnapshotCorrupt(msg)
    if digest.hexdigest() != header.sha256_of_rows:
        msg = f"{name} rows do not match the header's SHA-256"
        raise SnapshotCorrupt(msg)


def read_row_lines(path: Path) -> Iterator[PriceRow]:
    """Read a plain JSON Lines file of price rows, as written in a snapshot's body.

    Used to build a snapshot from rows prepared by hand or by another tool. Blank lines are
    skipped. Every row must be for the same provider.

    Args:
        path: The rows file (not gzip-compressed).

    Yields:
        The rows in file order.

    Raises:
        SnapshotCorrupt: When a line is too long or not a valid price row, or the rows name
            more than one provider.
    """
    provider: str | None = None
    with path.open("rb") as stream:
        number = 0
        while line := stream.readline(MAX_LINE_BYTES + 1):
            number += 1
            if len(line) > MAX_LINE_BYTES:
                msg = f"{path.name} line {number} is longer than {MAX_LINE_BYTES} bytes"
                raise SnapshotCorrupt(msg)
            if not line.strip():
                continue
            try:
                row = PriceRow.model_validate_json(line)
            except ValidationError as exc:
                msg = f"{path.name} line {number} is not a valid price row"
                raise SnapshotCorrupt(msg) from exc
            provider = provider or row.provider
            if row.provider != provider:
                msg = (
                    f"{path.name} line {number} is for {row.provider}, earlier rows for {provider}"
                )
                raise SnapshotCorrupt(msg)
            yield row
