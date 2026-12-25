"""What can go wrong with a history on disk, and the exit code each ends a command with."""

from __future__ import annotations

from typing import Final

from stackweight.errors import StackweightError

__all__ = [
    "EXIT_FAILED",
    "EXIT_SERVER",
    "EXIT_USAGE",
    "BadProject",
    "Busy",
    "Conflicted",
    "Damaged",
    "NoRepository",
    "RefNotFound",
    "RepoError",
    "Unreadable",
]

EXIT_FAILED: Final = 1
"""Something could not be read, or the answer is no."""
EXIT_USAGE: Final = 2
"""A usage error, or no project here."""
EXIT_SERVER: Final = 3
"""The server cannot be reached or refused."""


class RepoError(StackweightError):
    """A command cannot go on. The message says why, and ``hint`` what to do."""

    exit_code: int = EXIT_FAILED

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        """Keep the message and what helps."""
        super().__init__(message)
        self.hint = hint


class NoRepository(RepoError):
    """No ``.stackweight`` here or in any folder above."""

    exit_code = EXIT_USAGE


class BadProject(RepoError):
    """The project file or a value in it is not valid."""

    exit_code = EXIT_USAGE


class Busy(RepoError):
    """Another run holds the lock."""


class Damaged(RepoError):
    """Something in the history does not match its checksum or cannot be read."""


class RefNotFound(RepoError):
    """Nothing has this name."""


class Conflicted(RepoError):
    """Both sides changed the same thing."""


class Unreadable(RepoError):
    """A deployment could not be read, so nothing was saved."""
