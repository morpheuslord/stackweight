"""Split streamed text into lines without holding more than one line in memory."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Final

from stackweight.pricing.errors import FetchError

MAX_LINE_CHARS: Final = 1 << 20
"""The longest line accepted from a price file (1 MiB of text)."""


def iter_lines(chunks: Iterable[str], max_line_chars: int = MAX_LINE_CHARS) -> Iterator[str]:
    """Yield lines from text chunks, each ending in a newline except possibly the last.

    Args:
        chunks: Text as it arrives.
        max_line_chars: Lines longer than this raise, so a file without newlines cannot make
            the reader buffer it whole.

    Raises:
        FetchError: When a line is longer than ``max_line_chars``.
    """
    pending = ""
    for chunk in chunks:
        if not chunk:
            continue
        pieces = (pending + chunk).splitlines(keepends=True)
        pending = ""
        if pieces and not pieces[-1].endswith(("\n", "\r")):
            pending = pieces.pop()
        yield from pieces
        if len(pending) > max_line_chars:
            msg = f"a line in the price file is longer than {max_line_chars} characters"
            raise FetchError(msg)
    if pending:
        yield pending
