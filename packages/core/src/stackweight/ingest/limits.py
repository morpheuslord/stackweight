"""Limits applied while extracting an uploaded archive.

The defaults follow the design's ingestion limits; the server can pass stricter values.
"""

from __future__ import annotations

from dataclasses import dataclass, fields

MAX_ARCHIVE_ENTRIES = 20_000
"""Most entries (files and directories) an archive may hold."""

MAX_EXTRACTED_BYTES = 1_073_741_824
"""Most bytes written across all extracted entries, counted while streaming (1 GiB)."""

MAX_COMPRESSION_RATIO = 200
"""Highest uncompressed-to-compressed size ratio allowed for any one extracted entry."""


@dataclass(frozen=True, slots=True)
class ArchiveLimits:
    """Bounds for one archive extraction.

    Attributes:
        max_entries: Most entries the archive may list, directories included.
        max_extracted_bytes: Most bytes the extractor may write in total.
        max_compression_ratio: Highest ratio of bytes written to compressed bytes per entry.

    Raises:
        ValueError: When a limit is not a positive integer.
    """

    max_entries: int = MAX_ARCHIVE_ENTRIES
    max_extracted_bytes: int = MAX_EXTRACTED_BYTES
    max_compression_ratio: int = MAX_COMPRESSION_RATIO

    def __post_init__(self) -> None:
        """Check that every limit is positive."""
        for f in fields(self):
            value = getattr(self, f.name)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                msg = f"{f.name} must be a positive integer, got {value!r}"
                raise ValueError(msg)


DEFAULT_ARCHIVE_LIMITS = ArchiveLimits()
"""The limits used when the caller passes none."""
