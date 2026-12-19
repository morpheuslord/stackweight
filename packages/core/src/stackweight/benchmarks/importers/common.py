"""Shared pieces of the benchmark importers."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from datetime import date
from typing import Final

from pydantic import ValidationError

from stackweight.benchmarks.model import BenchmarkEntry, SourceRef
from stackweight.errors import StackweightError
from stackweight.load.operations import DIMENSION_UNITS, Dimension
from stackweight.models.values import JSONValue

__all__ = ["MAX_IMPORT_CHARS", "BenchmarkImportError", "check_size", "make_entry"]

MAX_IMPORT_CHARS: Final = 16 * 1024 * 1024
"""Longest tool output an importer reads, in characters."""


class BenchmarkImportError(StackweightError):
    """Tool output could not be read as a benchmark result."""


def check_size(text: str, tool: str) -> None:
    """Refuse output longer than :data:`MAX_IMPORT_CHARS`.

    Raises:
        BenchmarkImportError: When ``text`` is too long.
    """
    if len(text) > MAX_IMPORT_CHARS:
        msg = f"{tool} output is longer than {MAX_IMPORT_CHARS} characters"
        raise BenchmarkImportError(msg)


def make_entry(
    tool: str,
    dimension: Dimension,
    value: float,
    match: Mapping[str, JSONValue],
    retrieved: date,
    conditions: str,
) -> BenchmarkEntry:
    """Build a ``user_measured`` entry for one figure from a tool run.

    The id is ``user.<tool>.<dimension>.<date>.<hash>``, where the hash covers the match keys,
    so the same run imported twice gives the same id.

    Raises:
        BenchmarkImportError: When the figure is not above zero or ``match`` is not valid.
    """
    if not math.isfinite(value) or value <= 0:
        msg = f"{tool} reported {value!r} for {dimension.value}; a capacity must be above zero"
        raise BenchmarkImportError(msg)
    key = json.dumps({"match": dict(match), "dimension": dimension.value}, sort_keys=True)
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:10]
    try:
        return BenchmarkEntry(
            id=f"user.{tool}.{dimension.value}.{retrieved.isoformat()}.{digest}",
            match=dict(match),
            dimension=dimension,
            capacity=value,
            unit=DIMENSION_UNITS[dimension],
            method="user_measured",
            source=SourceRef(title=f"{tool} run on {retrieved.isoformat()}", retrieved=retrieved),
            conditions=conditions or None,
        )
    except ValidationError as e:
        problems = "; ".join(
            str(err["msg"]).removeprefix("Value error, ") for err in e.errors(include_url=False)
        )
        raise BenchmarkImportError(problems) from None
