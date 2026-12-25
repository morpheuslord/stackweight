"""How often Python's cycle collector runs in the command line and the server.

The collector looks for objects that refer to each other in circles by walking every container
alive. An evaluation of a large stack creates a million of them and hardly any circles, so with
Python's own settings a third of its time went into walks that found nothing.
"""

from __future__ import annotations

import gc
from typing import Final

__all__ = ["collect_rarely"]

_YOUNG: Final = 50_000
"""New containers between two looks at the youngest ones (Python's own setting is 2,000)."""
_MIDDLE: Final = 20
"""Looks at the youngest containers for each look at the ones that survived them."""


def collect_rarely() -> None:
    """Make the collector run less often in this process, and leave out what is loaded so far.

    Call it once at the start of a program, after its imports. Memory is still freed as soon as
    nothing refers to it; only circles wait longer.
    """
    gc.collect()
    gc.freeze()  # modules and models live as long as the process
    gc.set_threshold(_YOUNG, _MIDDLE, _MIDDLE)
