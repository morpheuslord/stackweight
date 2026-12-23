"""A one-line progress display on standard error for long CLI runs.

The line shows the stage, the steps done, the percentage and, once it can be estimated, the
time left: ``Load sweep: point 7 of 20, 35%, about 12 s left``. It is drawn only when standard
error is a terminal that understands cursor control, so pipes, files and CI logs stay clean,
and never with ``--quiet``. Runs shorter than half a second show nothing. The line is cleared
when the run ends, so the command's own output starts on a clean line.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from types import TracebackType
from typing import Annotated, Self, TextIO

import typer

from stackweight.progress import (
    EtaEstimator,
    Progress,
    ProgressStage,
    StageReporter,
    Throttle,
    describe,
    format_eta,
)

__all__ = ["ProgressLine", "Quiet", "progress_text", "show_progress"]

Quiet = Annotated[
    bool,
    typer.Option(
        "--quiet",
        "-q",
        help="Do not show the progress line. It is shown only when standard error is a terminal.",
    ),
]

_CLEAR = "\r\x1b[2K"
SHOW_AFTER_SECONDS = 0.5
"""A run that ends before this shows no progress line."""


def show_progress(stream: TextIO, *, quiet: bool) -> bool:
    """Whether a progress line may be drawn on ``stream``."""
    if quiet or os.environ.get("TERM") == "dumb":
        return False
    isatty = getattr(stream, "isatty", None)
    return bool(isatty is not None and isatty())


def progress_text(progress: Progress, eta_seconds: float | None) -> str:
    """Return the words of one progress line."""
    parts = [describe(progress), f"{round(progress.fraction * 100)}%"]
    eta = format_eta(eta_seconds)
    if eta is not None:
        parts.append(eta)
    return ", ".join(parts)


class ProgressLine:
    """Draws progress reports on one line; use as a context manager and pass it as a callback.

    Args:
        stream: Where the line is drawn; standard error when None.
        quiet: Draw nothing.
        clock: A monotonic clock, for tests.
    """

    def __init__(
        self,
        stream: TextIO | None = None,
        *,
        quiet: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Decide whether to draw and start the clock."""
        self._stream = stream if stream is not None else sys.stderr
        self._enabled = show_progress(self._stream, quiet=quiet)
        self._clock = clock
        self._eta = EtaEstimator(clock=clock)
        self._throttle = Throttle(self._draw, interval=0.1, clock=clock)
        self._drawn = False

    @property
    def enabled(self) -> bool:
        """Whether the line is drawn."""
        return self._enabled

    def __call__(self, progress: Progress) -> None:
        """Take one report."""
        if self._enabled:
            self._throttle(progress)

    def stage(self, stage: ProgressStage) -> Callable[[int, int], None] | None:
        """Return a ``(done, total)`` callback for an engine that runs one stage only.

        None when nothing is drawn, so the engine skips its reports.
        """
        if not self._enabled:
            return None
        step = StageReporter(self, {stage: 1.0}).step

        def report(done: int, total: int) -> None:
            step(stage, done, total)

        return report

    def show(self, text: str) -> None:
        """Draw ``text`` as the line now, for reports that arrive already worded."""
        if not self._enabled:
            return
        self._stream.write(_CLEAR + text)
        self._stream.flush()
        self._drawn = True

    def _draw(self, progress: Progress) -> None:
        eta = self._eta.update(progress.fraction)
        if self._eta.elapsed >= SHOW_AFTER_SECONDS:
            self.show(progress_text(progress, eta))

    def close(self) -> None:
        """Clear the line, if one was drawn."""
        if self._drawn:
            self._stream.write(_CLEAR)
            self._stream.flush()
            self._drawn = False

    def __enter__(self) -> Self:
        """Return the line."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Clear the line."""
        self.close()
