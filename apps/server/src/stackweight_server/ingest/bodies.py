"""Read large request bodies as streams, enforcing size limits while reading.

Nothing here trusts ``Content-Length`` beyond an early refusal: bytes are counted as they
arrive, and a body that passes the limit is refused at that moment with any partial file
deleted.
"""

from __future__ import annotations

import contextlib
import uuid
import zlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Final

from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import MultipartParser, parse_options_header

from stackweight_server.problems import (
    BadRequestProblem,
    PayloadTooLargeProblem,
    Problem,
)

ZIP_MAGIC: Final = (b"PK\x03\x04", b"PK\x05\x06")
MULTIPART_OVERHEAD: Final = 1 << 20
"""Bytes allowed in a multipart body beyond the file itself (headers and other fields)."""
_RAW_TYPES: Final = frozenset(
    {"application/zip", "application/x-zip-compressed", "application/octet-stream"}
)
_FILE_FIELD: Final = b"file"
MAX_FORM_FIELDS: Final = 16
MAX_FORM_FIELD_BYTES: Final = 4096


class UnsupportedMediaTypeProblem(Problem):
    """The body is not in a format this endpoint reads (415)."""

    status = 415
    title = "Unsupported media type"


def too_large(limit: int, what: str) -> PayloadTooLargeProblem:
    """Return the problem for a body past ``limit`` bytes."""
    return PayloadTooLargeProblem(
        f"The {what} is larger than the limit of {limit} bytes.",
        extra={"code": "payload_too_large", "limit_bytes": limit},
    )


def check_declared_length(content_length: str | None, limit: int, what: str) -> None:
    """Refuse at once when ``Content-Length`` already says the body is too large."""
    if content_length is None:
        return
    try:
        declared = int(content_length)
    except ValueError as exc:
        raise BadRequestProblem("Content-Length is not a number.") from exc
    if declared > limit:
        raise too_large(limit, what)


class _FileSink:
    """Writes bytes to a file and counts them against a limit."""

    def __init__(self, path: Path, limit: int) -> None:
        self.path = path
        self.limit = limit
        self.size = 0
        self.head = b""
        self._handle = path.open("xb")

    def write(self, data: bytes) -> None:
        self.size += len(data)
        if self.size > self.limit:
            raise too_large(self.limit, "upload")
        if len(self.head) < 4:
            self.head += data[: 4 - len(self.head)]
        self._handle.write(data)

    def close(self) -> None:
        self._handle.close()


class _MultipartFile:
    """Feeds a multipart body to the parser: writes the ``file`` field, keeps short text ones."""

    def __init__(self, boundary: bytes, sink: _FileSink) -> None:
        self.sink = sink
        self.found = False
        self.fields: dict[str, bytes] = {}
        self._in_file = False
        self._text: str | None = None
        self._field = b""
        self._value = b""
        self._disposition = b""
        self.parser = MultipartParser(
            boundary,
            {
                "on_part_begin": self._begin,
                "on_header_field": self._header_field,
                "on_header_value": self._header_value,
                "on_header_end": self._header_end,
                "on_headers_finished": self._headers_done,
                "on_part_data": self._data,
                "on_part_end": self._end,
            },
            max_size=sink.limit + MULTIPART_OVERHEAD,
        )

    def _begin(self) -> None:
        self._disposition = b""
        self._in_file = False

    def _header_field(self, data: bytes, start: int, end: int) -> None:
        self._field += data[start:end]

    def _header_value(self, data: bytes, start: int, end: int) -> None:
        self._value += data[start:end]

    def _header_end(self) -> None:
        if self._field.lower() == b"content-disposition":
            self._disposition = self._value
        self._field, self._value = b"", b""

    def _headers_done(self) -> None:
        _, params = parse_options_header(self._disposition)
        name = params.get(b"name")
        self._text = None
        if name == _FILE_FIELD and not self.found:
            self._in_file = True
            self.found = True
        elif name and b"filename" not in params and len(self.fields) < MAX_FORM_FIELDS:
            self._text = name.decode("utf-8", "replace")
            self.fields[self._text] = b""

    def _data(self, data: bytes, start: int, end: int) -> None:
        if self._in_file:
            self.sink.write(data[start:end])
        elif self._text is not None:
            self.fields[self._text] += data[start:end]
            if len(self.fields[self._text]) > MAX_FORM_FIELD_BYTES:
                raise too_large(MAX_FORM_FIELD_BYTES, "form field")

    def _end(self) -> None:
        self._in_file = False
        self._text = None


async def save_zip_upload(
    stream: AsyncIterator[bytes], content_type: str, directory: Path, limit: int
) -> tuple[Path, int, dict[str, str]]:
    """Stream an uploaded zip to a new file in ``directory``.

    The body is either the zip itself (``application/zip`` or ``application/octet-stream``)
    or ``multipart/form-data`` with the zip in the field ``file``.

    Args:
        stream: The request body.
        content_type: The request's ``Content-Type``.
        directory: Where to write; created when missing.
        limit: Most bytes the zip may have.

    Returns:
        The written file, its size and the form's other text fields.

    Raises:
        PayloadTooLargeProblem: The zip passed ``limit``; nothing is kept.
        UnsupportedMediaTypeProblem: The content type is not supported, or the file is not
            a zip archive.
        BadRequestProblem: The multipart body is malformed or has no ``file`` field.
    """
    media, params = parse_options_header(content_type or "")
    media_type = media.decode("latin-1").lower()
    if media_type not in _RAW_TYPES and media_type != "multipart/form-data":
        raise UnsupportedMediaTypeProblem(
            "Send the archive as application/zip or as multipart/form-data field 'file'."
        )
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f".upload-{uuid.uuid4().hex}.part"
    sink = _FileSink(path, limit)
    fields: dict[str, str] = {}
    try:
        if media_type == "multipart/form-data":
            boundary = params.get(b"boundary")
            if not boundary:
                raise BadRequestProblem("The multipart body has no boundary.")
            parts = _MultipartFile(boundary, sink)
            total = 0
            async for chunk in stream:
                total += len(chunk)
                if total > limit + MULTIPART_OVERHEAD:
                    raise too_large(limit, "upload")
                parts.parser.write(chunk)
            parts.parser.finalize()
            if not parts.found:
                raise BadRequestProblem("The form has no field named 'file'.")
            fields = {k: v.decode("utf-8", "replace") for k, v in parts.fields.items()}
        else:
            async for chunk in stream:
                sink.write(chunk)
        sink.close()
        if not sink.head.startswith(ZIP_MAGIC):
            raise UnsupportedMediaTypeProblem(
                "The file is not a zip archive.", extra={"code": "not_a_zip"}
            )
    except MultipartParseError as exc:
        sink.close()
        path.unlink(missing_ok=True)
        raise BadRequestProblem("The multipart body could not be read.") from exc
    except BaseException:
        sink.close()
        path.unlink(missing_ok=True)
        raise
    return path, sink.size, fields


def _finished(inflater: zlib._Decompress) -> bool:
    return bool(inflater.eof)


async def read_gzip_body(
    stream: AsyncIterator[bytes], max_compressed: int, max_decompressed: int
) -> bytes:
    """Read and decompress a gzip body, enforcing both size limits while reading.

    Args:
        stream: The request body.
        max_compressed: Most bytes the body may have as sent.
        max_decompressed: Most bytes it may expand to.

    Returns:
        The decompressed bytes.

    Raises:
        PayloadTooLargeProblem: A limit was passed.
        BadRequestProblem: The body is not one complete gzip stream.
    """
    inflater = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
    out = bytearray()
    received = 0
    try:
        async for chunk in stream:
            received += len(chunk)
            if received > max_compressed:
                raise too_large(max_compressed, "compressed payload")
            if _finished(inflater):
                if chunk:
                    raise BadRequestProblem("The body has data after the gzip stream.")
                continue
            data = chunk
            while data:
                room = max_decompressed - len(out) + 1
                out += inflater.decompress(data, room)
                if len(out) > max_decompressed:
                    raise too_large(max_decompressed, "decompressed payload")
                data = inflater.unconsumed_tail
                if _finished(inflater):
                    if inflater.unused_data:
                        raise BadRequestProblem("The body has data after the gzip stream.")
                    break
    except zlib.error as exc:
        raise BadRequestProblem("The body is not valid gzip data.") from exc
    if not _finished(inflater):
        raise BadRequestProblem("The gzip stream is incomplete.")
    return bytes(out)


def remove_quietly(path: Path) -> None:
    """Delete a file, ignoring a file that is already gone."""
    with contextlib.suppress(FileNotFoundError):
        path.unlink()
