"""sysbench OLTP text output to database read and write capacity.

Read and write query counts from the "SQL statistics" block are divided by the total run time
to give ``db_read_per_s`` and ``db_write_per_s``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from typing import Final

from stackweight.benchmarks.importers.common import BenchmarkImportError, check_size, make_entry
from stackweight.benchmarks.model import BenchmarkEntry
from stackweight.load.operations import Dimension
from stackweight.models.values import JSONValue

__all__ = ["parse_sysbench"]

_NUMBER: Final = r"([0-9]+(?:\.[0-9]+)?)"


def _number(text: str, label: str, suffix: str = "") -> float | None:
    match = re.search(rf"^\s*{re.escape(label)}:\s*{_NUMBER}{suffix}", text, re.MULTILINE)
    return float(match.group(1)) if match else None


def parse_sysbench(
    text: str, match: Mapping[str, JSONValue], retrieved: date
) -> list[BenchmarkEntry]:
    """Read a sysbench OLTP run.

    Args:
        text: sysbench's standard output.
        match: The tested configuration.
        retrieved: The run date.

    Returns:
        A ``db_read_per_s`` entry if the run read, and a ``db_write_per_s`` entry if it wrote.

    Raises:
        BenchmarkImportError: When the output has no SQL statistics or run time.
    """
    check_size(text, "sysbench")
    if "SQL statistics:" not in text:
        msg = "no 'SQL statistics' in the sysbench output; only OLTP runs can be imported"
        raise BenchmarkImportError(msg)
    seconds = _number(text, "total time", "s")
    if not seconds:
        msg = "no total time in the sysbench output"
        raise BenchmarkImportError(msg)
    reads = _number(text, "read") or 0.0
    writes = _number(text, "write") or 0.0
    if reads <= 0 and writes <= 0:
        msg = "the sysbench run made no reads or writes"
        raise BenchmarkImportError(msg)
    parts: list[str] = []
    for label, name, unit in (
        ("Number of threads", "threads", ""),
        ("total time", "total time", " s"),
        ("95th percentile", "latency p95", " ms"),
        ("ignored errors", "ignored errors", ""),
    ):
        value = _number(text, label, "s" if label == "total time" else "")
        if value is not None:
            parts.append(f"{name} {value:g}{unit}")
    conditions = "; ".join(parts)
    entries: list[BenchmarkEntry] = []
    for dimension, count in ((Dimension.DB_READ_PER_S, reads), (Dimension.DB_WRITE_PER_S, writes)):
        if count > 0:
            rate = count / seconds
            entries.append(make_entry("sysbench", dimension, rate, match, retrieved, conditions))
    return entries
