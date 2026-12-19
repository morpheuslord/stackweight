"""Errors raised while compiling or evaluating expressions."""

from stackweight.errors import StackweightError


class ExpressionError(StackweightError):
    """An expression could not be compiled or evaluated.

    Attributes:
        source: The expression source text.
        message: What went wrong, in plain words.
    """

    def __init__(self, source: str, message: str) -> None:
        """Create the error for ``source`` with ``message``."""
        super().__init__(message)
        self.source = source
        self.message = message
