"""pgbench text output to database read and write capacity.

The transactions per second figure becomes ``db_read_per_s`` for a select-only run, and both
``db_write_per_s`` and ``db_read_per_s`` for the built-in TPC-B-like and simple-update runs,
whose transactions each read and write. Runs of custom scripts are refused, because their
read and write mix is not known. The figure without connection time is preferred.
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

__all__ = ["parse_pgbench"]

_TYPE: Final = re.compile(r"^transaction type:\s*(.+?)\s*$", re.MULTILINE)
_TPS: Final = re.compile(r"^tps = ([0-9]+(?:\.[0-9]+)?)\s*(?:\((.*)\))?", re.MULTILINE)
_EXCLUDING: Final = ("without initial connection time", "excluding connections establishing")
_CONDITIONS: Final = (
    ("scaling factor", "scale"),
    ("query mode", "query mode"),
    ("number of clients", "clients"),
    ("number of threads", "threads"),
    ("duration", "duration"),
    ("number of transactions per client", "transactions per client"),
    ("latency average", "latency average"),
    ("number of failed transactions", "failed transactions"),
)


def _field(text: str, name: str) -> str | None:
    match = re.search(rf"^{re.escape(name)}\s*[:=]\s*(.+?)\s*$", text, re.MULTILINE)
    return match.group(1) if match else None


def _tps(text: str) -> float:
    found = _TPS.findall(text)
    if not found:
        msg = "no 'tps = ...' line in the pgbench output"
        raise BenchmarkImportError(msg)
    for value, note in found:
        if any(phrase in note for phrase in _EXCLUDING):
            return float(value)
    return float(found[-1][0])


def parse_pgbench(
    text: str, match: Mapping[str, JSONValue], retrieved: date
) -> list[BenchmarkEntry]:
    """Read a pgbench run.

    Args:
        text: pgbench's standard output.
        match: The tested configuration, such as ``{"provider": "aws", "type":
            "aws_db_instance", "instance_class": "db.m6g.large"}``.
        retrieved: The run date.

    Returns:
        One entry per dimension the run measured.

    Raises:
        BenchmarkImportError: When the output is not a pgbench run of a built-in script.
    """
    check_size(text, "pgbench")
    kind = _TYPE.search(text)
    if kind is None:
        msg = "no 'transaction type' line in the pgbench output"
        raise BenchmarkImportError(msg)
    transaction = kind.group(1)
    if "select only" in transaction:
        dimensions = [Dimension.DB_READ_PER_S]
    elif "TPC-B" in transaction or "simple update" in transaction:
        dimensions = [Dimension.DB_WRITE_PER_S, Dimension.DB_READ_PER_S]
    else:
        msg = (
            f"transaction type {transaction!r} is a custom script; "
            "its read and write mix is not known"
        )
        raise BenchmarkImportError(msg)
    tps = _tps(text)
    parts = [f"transaction type {transaction.removeprefix('<builtin: ').removesuffix('>')}"]
    for name, label in _CONDITIONS:
        value = _field(text, name)
        if value is not None:
            parts.append(f"{label} {value}")
    conditions = "; ".join(parts)
    return [make_entry("pgbench", d, tps, match, retrieved, conditions) for d in dimensions]
