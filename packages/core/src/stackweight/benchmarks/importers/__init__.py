"""Importers that turn benchmark tool output into ``user_measured`` entries.

Each importer takes the tool's output, the ``match`` keys of the configuration that was
tested (at least ``provider`` and ``type``) and the run date, and returns entries a project
can layer over the library.
"""

from stackweight.benchmarks.importers.common import BenchmarkImportError
from stackweight.benchmarks.importers.jmeter import parse_jmeter_csv
from stackweight.benchmarks.importers.k6 import parse_k6_summary
from stackweight.benchmarks.importers.pgbench import parse_pgbench
from stackweight.benchmarks.importers.sysbench import parse_sysbench

__all__ = [
    "BenchmarkImportError",
    "parse_jmeter_csv",
    "parse_k6_summary",
    "parse_pgbench",
    "parse_sysbench",
]
