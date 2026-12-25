"""Errors raised by the stack registry."""

from __future__ import annotations

from stackweight.errors import StackweightError


class StackNotFound(StackweightError):
    """The directory holds no root of any format."""
