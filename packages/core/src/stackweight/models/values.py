"""Attribute values with provenance, and the ``Unknown`` marker used during evaluation."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, model_validator

type JSONValue = bool | int | float | str | list[JSONValue] | dict[str, JSONValue] | None


class Source(StrEnum):
    """Where an attribute's value came from."""

    CODE = "code"
    VARIABLE = "variable"
    DEFAULT = "default"
    ASSUMED = "assumed"
    HIDDEN = "hidden"
    USAGE = "usage"
    OVERRIDE = "override"
    UNKNOWN = "unknown"
    DERIVED = "derived"


_REASON_REQUIRED = frozenset({Source.ASSUMED, Source.UNKNOWN})


class Origin(BaseModel):
    """A position in the stack's source files."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    file: str
    line: int | None = None


class AttrValue(BaseModel):
    """One attribute value with the source it came from.

    ``reason`` is required when the value is assumed or unknown, so every guess is visible.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    value: JSONValue
    source: Source
    reason: str | None = None
    origin: Origin | None = None

    @model_validator(mode="after")
    def _reason_when_required(self) -> Self:
        if self.source in _REASON_REQUIRED and not self.reason:
            msg = f"reason is required when source is {self.source.value}"
            raise ValueError(msg)
        return self

    @classmethod
    def unknown(cls, reason: str, origin: Origin | None = None) -> AttrValue:
        """Build an unknown value carrying ``reason``."""
        return cls(value=None, source=Source.UNKNOWN, reason=reason, origin=origin)

    @property
    def is_unknown(self) -> bool:
        """Whether the value is unknown."""
        return self.source is Source.UNKNOWN


@dataclass(frozen=True, slots=True)
class Unknown:
    """A value that cannot be known statically, with the reasons why.

    Evaluators return ``Unknown`` instead of guessing; combining unknowns unions their reasons.

    Attributes:
        reasons: Why the value is not known.
        text: The value as written, with ``${address.name}`` where each unknown part goes, for
            a reference or a string built from references. The access map reads it to follow
            ``"${aws_s3_bucket.media.arn}/*"`` to the bucket. Two unknowns with the same
            reasons are equal whatever their text.
        params: Parameters without a value that it depends on. Giving them one makes the value
            known.
    """

    reasons: frozenset[str]
    text: str | None = field(default=None, compare=False)
    params: frozenset[str] = field(default=frozenset(), compare=False)

    @staticmethod
    def of(reason: str) -> Unknown:
        """Build an ``Unknown`` with a single reason."""
        return Unknown(frozenset({reason}))

    def merge(self, other: Unknown) -> Unknown:
        """Return an ``Unknown`` holding the reasons and parameters of both."""
        return Unknown(self.reasons | other.reasons, params=self.params | other.params)

    def with_text(self, text: str) -> Unknown:
        """Return the same unknown inside a longer text."""
        return Unknown(self.reasons, text, self.params)

    def reason_text(self) -> str:
        """Return the reasons sorted and joined, for display and records."""
        return "; ".join(sorted(self.reasons))


def first_unknown(*values: object) -> Unknown | None:
    """Return the merge of every ``Unknown`` among ``values``, or ``None`` when all are known."""
    found: Unknown | None = None
    for value in values:
        if isinstance(value, Unknown):
            found = value if found is None else found.merge(value)
    return found
