"""Errors raised by price matching, fetchers and snapshot files."""

from __future__ import annotations

from stackweight.errors import StackweightError


class PricingError(StackweightError):
    """Base class for pricing errors."""


class TierError(PricingError, ValueError):
    """A set of price tiers cannot price the quantity asked for."""


class FetchError(PricingError):
    """A provider's pricing API returned something the fetcher cannot use.

    Attributes:
        resume_from: Where a later run can continue (a page URL or page token), when known.
        final: The provider refused the request, so asking again would get the same answer.
    """

    def __init__(
        self, message: str, *, resume_from: str | None = None, final: bool = False
    ) -> None:
        """Build the error with an optional resume point."""
        super().__init__(message)
        self.resume_from = resume_from
        self.final = final


class SnapshotCorrupt(PricingError):
    """A price snapshot file is malformed or does not match its header."""
