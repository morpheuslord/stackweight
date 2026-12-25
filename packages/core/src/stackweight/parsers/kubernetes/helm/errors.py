"""What stops a template."""

from __future__ import annotations

__all__ = ["TemplateError"]


class TemplateError(Exception):
    """A template that cannot be read or evaluated.

    Args:
        message: What is wrong, in plain words.
        name: The template it is in, when known.
        line: The line in that template.
    """

    def __init__(self, message: str, name: str | None = None, line: int | None = None) -> None:
        """Keep the message and the place."""
        super().__init__(message)
        self.message = message
        self.name = name
        self.line = line

    def at(self, name: str, line: int) -> TemplateError:
        """Return the error with a place, unless it has one."""
        return self if self.line is not None else TemplateError(self.message, name, line)
