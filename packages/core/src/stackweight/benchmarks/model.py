"""Benchmark entries: the capacity of a resource configuration on one dimension.

An entry says "a resource matching these keys handles this much on this dimension", with the
source the number came from (design section 10.3). Capacity is either a number or a CEL
``formula`` over ``spec`` (the instance specification: ``vcpu``, ``memory_gib``,
``network_gbps``, ``ebs_mbps``) and ``attrs`` (the resource's attributes), for entries derived
from documented specifications.

Every entry has a source with a retrieval date. Library entries also need the source's URL;
``user_measured`` entries, imported from a project's own runs, may have none.
"""

from __future__ import annotations

import math
import re
from datetime import date
from typing import Annotated, Final, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    PrivateAttr,
    model_validator,
)

from stackweight.expr import Expression, ExpressionError, compile_expression
from stackweight.load.operations import Dimension
from stackweight.models.values import JSONValue
from stackweight.providers import PROVIDERS

__all__ = [
    "FORMULA_ROOTS",
    "BenchmarkEntry",
    "CapacityFigure",
    "FigureSource",
    "Method",
    "SourceRef",
]

type Method = Literal["vendor_documented", "measured_public", "derived", "user_measured"]

FORMULA_ROOTS: Final = frozenset({"spec", "attrs"})
"""The names a capacity formula may read."""

_ID: Final = re.compile(r"^[a-z0-9][a-z0-9_.\-]*$")
_PROVIDERS: Final = frozenset(PROVIDERS)


def _entry_id(value: str) -> str:
    if not _ID.match(value):
        msg = "id must be lower case letters, digits, '.', '_' and '-'"
        raise ValueError(msg)
    return value


def _positive(value: float) -> float:
    if not math.isfinite(value) or value <= 0:
        msg = f"capacity must be a finite number above zero, got {value!r}"
        raise ValueError(msg)
    return value


class FigureSource(BaseModel):
    """Where a capacity figure comes from: a benchmark entry, or a limit someone wrote down.

    Attributes:
        title: The document or run, such as a page title or ``pgbench run on 2026-12-19``.
        url: The document's address, when it has one.
        retrieved: When the figure was read or measured; None for a limit in the definitions.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str = Field(min_length=1, max_length=300)
    url: HttpUrl | None = None
    retrieved: date | None = None


class SourceRef(FigureSource):
    """Where a benchmark entry comes from; it always says when the figure was read.

    ``url`` is required for every method but ``user_measured``.
    """

    retrieved: date


class BenchmarkEntry(BaseModel):
    """One capacity figure and the configurations it applies to.

    Attributes:
        id: Unique id, such as ``aws.s3.put_requests_per_prefix``.
        match: Keys a resource must equal: ``provider``, ``type``, ``region`` (the resource's
            placement) and any attribute, such as ``instance_class``.
        dimension: The capacity dimension.
        capacity: The figure, in ``unit``; None when ``formula`` is set.
        formula: CEL over ``spec`` and ``attrs`` giving the figure; only for ``derived``.
        unit: The figure's unit, matching the dimension's unit.
        scope: What the figure is per, such as ``per_resource`` or ``per_prefix``.
        method: How the figure was obtained.
        source: Where it comes from.
        conditions: Test conditions, for measured figures.
        notes: Anything else a reader should know.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: Annotated[str, AfterValidator(_entry_id)]
    match: dict[str, JSONValue]
    dimension: Dimension
    capacity: Annotated[float, AfterValidator(_positive)] | None = None
    formula: str | None = None
    unit: str = Field(min_length=1, max_length=40)
    scope: str = Field(default="per_resource", min_length=1, max_length=60)
    method: Method
    source: SourceRef
    conditions: str | None = Field(default=None, max_length=2000)
    notes: str | None = Field(default=None, max_length=2000)

    _expression: Expression | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.capacity is None) == (self.formula is None):
            msg = "give either capacity or formula, not both"
            raise ValueError(msg)
        if (self.formula is not None) != (self.method == "derived"):
            msg = "formula is used with method 'derived', and 'derived' needs a formula"
            raise ValueError(msg)
        if self.method != "user_measured" and self.source.url is None:
            msg = f"method {self.method} needs source.url"
            raise ValueError(msg)
        provider, type_ = self.match.get("provider"), self.match.get("type")
        if not isinstance(provider, str) or provider not in _PROVIDERS:
            msg = "match.provider must be aws, azure or gcp"
            raise ValueError(msg)
        if not isinstance(type_, str) or not type_:
            msg = "match.type must name a resource type"
            raise ValueError(msg)
        if self.formula is not None:
            self._expression = _compile_formula(self.formula)
        return self

    @property
    def expression(self) -> Expression | None:
        """The compiled formula, or None for a fixed capacity."""
        return self._expression


def _compile_formula(source: str) -> Expression:
    try:
        expression = compile_expression(source)
    except ExpressionError as e:
        msg = f"formula: {e.message}"
        raise ValueError(msg) from None
    stray = sorted(ref for ref in expression.references if ref.split(".")[0] not in FORMULA_ROOTS)
    if stray:
        msg = f"formula may read only spec and attrs, not {', '.join(stray)}"
        raise ValueError(msg)
    return expression


class CapacityFigure(BaseModel):
    """The capacity found for one resource and dimension, and the entry it came from."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    value: float
    entry_id: str
    method: Method
    source: FigureSource
    unit: str
    scope: str
