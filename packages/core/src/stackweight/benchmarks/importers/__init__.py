"""Importers that turn benchmark tool output into ``user_measured`` entries.

Each importer takes the tool's output, the ``match`` keys of the configuration that was
tested (at least ``provider`` and ``type``) and the run date, and returns entries a project
can layer over the library.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date
from types import MappingProxyType
from typing import Final

from stackweight.benchmarks.importers.common import BenchmarkImportError
from stackweight.benchmarks.importers.jmeter import parse_jmeter_csv
from stackweight.benchmarks.importers.k6 import parse_k6_summary
from stackweight.benchmarks.importers.pgbench import parse_pgbench
from stackweight.benchmarks.importers.sysbench import parse_sysbench
from stackweight.benchmarks.model import BenchmarkEntry
from stackweight.models.values import JSONValue

__all__ = [
    "IMPORTERS",
    "BenchmarkImportError",
    "Importer",
    "parse_jmeter_csv",
    "parse_k6_summary",
    "parse_pgbench",
    "parse_sysbench",
]

type Importer = Callable[[str, Mapping[str, JSONValue], date], list[BenchmarkEntry]]

IMPORTERS: Final[Mapping[str, Importer]] = MappingProxyType(
    {
        "pgbench": parse_pgbench,
        "sysbench": parse_sysbench,
        "k6": parse_k6_summary,
        "jmeter": parse_jmeter_csv,
    }
)
"""The importer of each tool, by the name people type."""
