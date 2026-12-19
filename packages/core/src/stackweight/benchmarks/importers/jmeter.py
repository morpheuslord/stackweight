"""JMeter CSV results to API request capacity.

Two CSV shapes are read:

- a results file (JTL) with ``timeStamp`` and ``elapsed`` columns: throughput is the number of
  samples over the time from the first start to the last end;
- a Summary or Aggregate Report saved as CSV: the ``Throughput`` of the ``TOTAL`` row (or the
  only row), converted to per second.

Either becomes ``api_request_per_s``; the conditions record the error rate and sample count.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Final

from stackweight.benchmarks.importers.common import BenchmarkImportError, check_size, make_entry
from stackweight.benchmarks.model import BenchmarkEntry
from stackweight.load.operations import Dimension
from stackweight.models.values import JSONValue

__all__ = ["parse_jmeter_csv"]

_PER: Final = {"sec": 1.0, "min": 60.0, "hour": 3600.0}
_THROUGHPUT: Final = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(?:/\s*(sec|min|hour))?\s*$")


def _float(text: str, what: str) -> float:
    try:
        return float(text.strip().rstrip("%"))
    except ValueError:
        msg = f"{what} {text!r} is not a number"
        raise BenchmarkImportError(msg) from None


def _from_results(header: Sequence[str], rows: list[list[str]]) -> tuple[float, str]:
    index = {name: i for i, name in enumerate(header)}
    starts: list[float] = []
    ends: list[float] = []
    errors = 0
    threads = 0.0
    for row in rows:
        if len(row) < len(header):
            continue
        start = _float(row[index["timeStamp"]], "timeStamp")
        starts.append(start)
        ends.append(start + _float(row[index["elapsed"]], "elapsed"))
        if "success" in index and row[index["success"]].strip().lower() == "false":
            errors += 1
        if "allThreads" in index:
            threads = max(threads, _float(row[index["allThreads"]], "allThreads"))
    if not starts:
        msg = "the JMeter results have no samples"
        raise BenchmarkImportError(msg)
    seconds = (max(ends) - min(starts)) / 1000
    if seconds <= 0:
        msg = "the JMeter results cover no time"
        raise BenchmarkImportError(msg)
    parts = [
        f"samples {len(starts)}",
        f"error rate {errors / len(starts) * 100:.2f}%",
        f"duration {seconds:g} s",
    ]
    if threads:
        parts.append(f"max threads {threads:g}")
    return len(starts) / seconds, "; ".join(parts)


def _from_report(header: Sequence[str], rows: list[list[str]]) -> tuple[float, str]:
    index = {name: i for i, name in enumerate(header)}
    data = [row for row in rows if len(row) >= len(header)]
    total = [row for row in data if row[index["Label"]].strip().upper() == "TOTAL"]
    if total:
        row = total[0]
    elif len(data) == 1:
        row = data[0]
    else:
        msg = "the JMeter report has several labels and no TOTAL row"
        raise BenchmarkImportError(msg)
    found = _THROUGHPUT.match(row[index["Throughput"]])
    if found is None:
        msg = f"throughput {row[index['Throughput']]!r} is not a rate"
        raise BenchmarkImportError(msg)
    rate = float(found.group(1)) / _PER[found.group(2) or "sec"]
    parts: list[str] = []
    for column, label in (("# Samples", "samples"), ("Error %", "error rate")):
        if column in index:
            parts.append(f"{label} {row[index[column]].strip()}")
    return rate, "; ".join(parts)


def parse_jmeter_csv(
    text: str, match: Mapping[str, JSONValue], retrieved: date
) -> list[BenchmarkEntry]:
    """Read JMeter CSV results or a saved Summary or Aggregate Report.

    Args:
        text: The CSV text.
        match: The tested configuration.
        retrieved: The run date.

    Returns:
        One ``api_request_per_s`` entry.

    Raises:
        BenchmarkImportError: When the CSV is neither shape or holds no usable rows.
    """
    check_size(text, "JMeter")
    try:
        rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    except csv.Error as e:
        msg = f"the JMeter CSV could not be read: {e}"
        raise BenchmarkImportError(msg) from None
    if not rows:
        msg = "the JMeter CSV is empty"
        raise BenchmarkImportError(msg)
    header = [name.strip() for name in rows[0]]
    if {"timeStamp", "elapsed"} <= set(header):
        rate, conditions = _from_results(header, rows[1:])
    elif {"Label", "Throughput"} <= set(header):
        rate, conditions = _from_report(header, rows[1:])
    else:
        msg = "the CSV is not JMeter results (timeStamp, elapsed) or a report (Label, Throughput)"
        raise BenchmarkImportError(msg)
    return [make_entry("jmeter", Dimension.API_REQUEST_PER_S, rate, match, retrieved, conditions)]
