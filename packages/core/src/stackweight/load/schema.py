"""The definition file's data model (design section 10.2).

These models check shape only: types, required fields and value ranges. Cross-field checks
that need the whole document (driver references, operation names, units, relation cycles)
are made by :func:`stackweight.load.definitions.compile_definitions`, which reports every
problem at once as :class:`Diagnostic` entries.
"""

from __future__ import annotations

import math
import re
from typing import Annotated, Final, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from stackweight.errors import StackweightError
from stackweight.units import Every

__all__ = [
    "NAME_PATTERN",
    "PEAK_FACTOR_DRIVER",
    "ActionDef",
    "DefinitionDoc",
    "DefinitionError",
    "Diagnostic",
    "DriverDef",
    "HopDef",
    "RelationDef",
    "SelectorDef",
    "Target",
]

PEAK_FACTOR_DRIVER: Final = "peak_factor"
"""A count driver with this name sets the peak factor; it is never scaled."""

NAME_PATTERN: Final = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
"""Driver and action names: lower case letters, digits and underscores."""


def _finite_non_negative(value: float) -> float:
    if not math.isfinite(value) or value < 0:
        msg = f"must be a finite number of zero or more, got {value!r}"
        raise ValueError(msg)
    return value


type NonNegative = Annotated[float, AfterValidator(_finite_non_negative)]
type Amount = int | float | str


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Diagnostic(_Model):
    """One problem found in a definition set.

    Attributes:
        level: ``error`` stops the set from being saved; ``warning`` does not.
        path: Where the problem is, such as ``actions.send_message.rate``.
        message: What is wrong, in plain words.
    """

    level: Literal["error", "warning"]
    path: str
    message: str


class DefinitionError(StackweightError):
    """A definition set has errors.

    Attributes:
        diagnostics: Every problem found, errors first.
    """

    def __init__(self, diagnostics: list[Diagnostic]) -> None:
        """Create the error from ``diagnostics``."""
        self.diagnostics = sorted(diagnostics, key=lambda d: (d.level != "error", d.path))
        first = self.diagnostics[0] if self.diagnostics else None
        summary = f"{first.path}: {first.message}" if first else "invalid definitions"
        more = len(self.diagnostics) - 1
        super().__init__(summary + (f" (and {more} more)" if more > 0 else ""))


class DriverDef(_Model):
    """A business input: a count (``users``) or a rate (``messages_per_user``).

    A rate with ``per`` is per entity of that count driver (``20 per users per day``); a rate
    without ``per`` is absolute.
    """

    kind: Literal["count", "rate"]
    value: NonNegative
    per: str | None = None
    every: Every | None = None
    unit: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _rate_fields(self) -> Self:
        if self.kind == "count" and (self.per is not None or self.every is not None):
            msg = "a count driver takes no 'per' or 'every'"
            raise ValueError(msg)
        if self.kind == "rate" and self.every is None:
            msg = "a rate driver needs 'every' (second, minute, hour, day or month)"
            raise ValueError(msg)
        return self


class ActionDef(_Model):
    """Something the business does, at a rate, causing operations."""

    rate: str = Field(min_length=1)
    ops: dict[str, Amount] = Field(min_length=1)
    latency_ms: Amount | None = None
    description: str | None = Field(default=None, max_length=500)


class SelectorDef(_Model):
    """A target chosen by resource type and tag values."""

    type: str = Field(min_length=1)
    tags: dict[str, str] = Field(default_factory=dict)


type Target = str | SelectorDef
type Split = Literal["even", "weighted", "by_zone", "all"]


def _check_weights(split: str, weights: dict[str, NonNegative] | None) -> None:
    if split == "weighted" and not weights:
        msg = "split 'weighted' needs 'weights'"
        raise ValueError(msg)
    if split != "weighted" and weights:
        msg = "'weights' is only used with split 'weighted'"
        raise ValueError(msg)


class HopDef(_Model):
    """A following hop of a relation: the operation continues to these targets."""

    to: Target
    split: Split = "even"
    weights: dict[str, NonNegative] | None = None
    then: HopDef | None = None

    @model_validator(mode="after")
    def _weights(self) -> Self:
        _check_weights(self.split, self.weights)
        return self


class RelationDef(_Model):
    """Routes one operation to the resources that handle it."""

    op: str
    to: Target | None = None
    split: Split = "even"
    weights: dict[str, NonNegative] | None = None
    then: HopDef | None = None
    replicate_to: Target | list[Target] | None = None
    miss_ratio: Annotated[float, Field(ge=0, le=1)] | None = None
    miss_to: Target | None = None
    via: str | list[str] | None = None
    bytes_each: Amount | None = None

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if self.to is None and self.via is None:
            msg = "a relation needs 'to', 'via' or both"
            raise ValueError(msg)
        if self.to is None and (self.then or self.replicate_to or self.miss_to):
            msg = "'then', 'replicate_to' and 'miss_to' need 'to'"
            raise ValueError(msg)
        if (self.miss_ratio is None) != (self.miss_to is None):
            msg = "'miss_ratio' and 'miss_to' go together"
            raise ValueError(msg)
        _check_weights(self.split, self.weights)
        return self

    def replicas(self) -> list[Target]:
        """Return ``replicate_to`` as a list."""
        if self.replicate_to is None:
            return []
        if isinstance(self.replicate_to, list):
            return list(self.replicate_to)
        return [self.replicate_to]

    def vias(self) -> list[str]:
        """Return ``via`` as a list."""
        if self.via is None:
            return []
        return [self.via] if isinstance(self.via, str) else list(self.via)


class DefinitionDoc(_Model):
    """A whole definition file."""

    version: Literal[1]
    drivers: dict[str, DriverDef] = Field(default_factory=dict)
    actions: dict[str, ActionDef] = Field(default_factory=dict)
    relations: list[RelationDef] = Field(default_factory=list)
