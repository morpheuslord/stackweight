"""Made-up passwords, keys and tokens for tests, built when a test runs.

A secret written into a test, even an invented one, looks to a scanner like a real one. With these
no such text is ever in a file, so the scan needs no exception.
"""

from __future__ import annotations

from hashlib import sha256
from typing import Final

_LONGEST: Final = 64


def made_up(prefix: str = "", name: str = "one", length: int = 24) -> str:
    """Return a text that looks like a secret: ``prefix``, then letters and digits.

    The same arguments give the same text on every run.

    Args:
        prefix: What such a token starts with, such as ``swk_``.
        name: Tells several secrets of one test apart.
        length: Characters after the prefix, 64 at most.
    """
    assert 0 < length <= _LONGEST
    return prefix + sha256(f"{prefix} {name}".encode()).hexdigest()[:length]
