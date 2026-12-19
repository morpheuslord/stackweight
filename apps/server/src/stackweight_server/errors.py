"""Exceptions raised by the Stackweight server outside of HTTP problem responses."""

from stackweight.errors import StackweightError


class ServerError(StackweightError):
    """Base class for server errors."""


class ConfigurationError(ServerError):
    """The server configuration is missing, contradictory or unreadable."""
