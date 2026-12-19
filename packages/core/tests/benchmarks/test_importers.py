from __future__ import annotations

import json
from datetime import date

import pytest

from stackweight.benchmarks.importers import (
    BenchmarkImportError,
    parse_jmeter_csv,
    parse_k6_summary,
    parse_pgbench,
    parse_sysbench,
)
from stackweight.benchmarks.importers.common import MAX_IMPORT_CHARS, make_entry
from stackweight.load.operations import Dimension

from .conftest import FIXTURES

OUTPUTS = FIXTURES / "outputs"
RUN = date(2026, 12, 19)
DB = {"provider": "aws", "type": "aws_db_instance", "instance_class": "db.m6g.large"}
API = {"provider": "aws", "type": "aws_instance", "instance_type": "c7g.large"}


def read(name: str) -> str:
    return (OUTPUTS / name).read_text()


def test_pgbench_tpcb_gives_writes_and_reads() -> None:
    entries = parse_pgbench(read("pgbench_tpcb.txt"), DB, RUN)
    assert [(e.dimension, e.capacity) for e in entries] == [
        (Dimension.DB_WRITE_PER_S, pytest.approx(1540.130021)),
        (Dimension.DB_READ_PER_S, pytest.approx(1540.130021)),
    ]
    first = entries[0]
    assert first.method == "user_measured"
    assert first.match == DB
    assert first.unit == "ops/s"
    assert first.source.title == "pgbench run on 2026-12-19"
    assert first.source.retrieved == RUN
    assert first.source.url is None
    assert first.id.startswith("user.pgbench.db_write_per_s.2026-12-19.")
    assert first.conditions is not None
    assert "transaction type TPC-B (sort of)" in first.conditions
    assert "clients 16" in first.conditions
    assert "latency average 10.389 ms" in first.conditions
    # The same run imported again gives the same ids.
    assert [e.id for e in parse_pgbench(read("pgbench_tpcb.txt"), DB, RUN)] == [
        e.id for e in entries
    ]


def test_pgbench_select_only_prefers_figure_without_connections() -> None:
    entries = parse_pgbench(read("pgbench_select_only_legacy.txt"), DB, RUN)
    assert [(e.dimension, e.capacity) for e in entries] == [(Dimension.DB_READ_PER_S, 20000.0)]


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("tps = 10 (without initial connection time)\n", "transaction type"),
        ("transaction type: <builtin: TPC-B (sort of)>\n", "tps"),
        ("transaction type: mixed.sql\ntps = 10\n", "custom script"),
        ("transaction type: <builtin: select only>\ntps = 0\n", "above zero"),
    ],
)
def test_pgbench_errors(text: str, fragment: str) -> None:
    with pytest.raises(BenchmarkImportError, match=fragment):
        parse_pgbench(text, DB, RUN)


def test_pgbench_uses_last_tps_without_a_note() -> None:
    text = "transaction type: <builtin: simple update>\ntps = 12.5\n"
    entries = parse_pgbench(text, DB, RUN)
    assert [e.capacity for e in entries] == [12.5, 12.5]


def test_sysbench_reads_and_writes_per_second() -> None:
    entries = parse_sysbench(read("sysbench_oltp_read_write.txt"), DB, RUN)
    assert [(e.dimension, e.capacity) for e in entries] == [
        (Dimension.DB_READ_PER_S, pytest.approx(700000 / 60.0004)),
        (Dimension.DB_WRITE_PER_S, pytest.approx(200000 / 60.0004)),
    ]
    assert entries[0].conditions == (
        "threads 8; total time 60.0004 s; latency p95 14.73 ms; ignored errors 0"
    )
    assert entries[0].source.title == "sysbench run on 2026-12-19"


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("CPU speed:\n    events per second:  1234.5\n", "SQL statistics"),
        ("SQL statistics:\n    read: 10\n", "total time"),
        (
            "SQL statistics:\n    read: 0\n    write: 0\n    total time: 10.0s\n",
            "no reads or writes",
        ),
    ],
)
def test_sysbench_errors(text: str, fragment: str) -> None:
    with pytest.raises(BenchmarkImportError, match=fragment):
        parse_sysbench(text, DB, RUN)


def test_sysbench_read_only_run() -> None:
    text = (
        "SQL statistics:\n    queries performed:\n        read: 600\n        write: 0\n"
        "    total time: 6.0s\n"
    )
    entries = parse_sysbench(text, DB, RUN)
    assert [(e.dimension, e.capacity) for e in entries] == [(Dimension.DB_READ_PER_S, 100.0)]
    assert entries[0].conditions == "total time 6 s"


def test_k6_summary_export() -> None:
    entries = parse_k6_summary(read("k6_summary_export.json"), API, RUN)
    assert len(entries) == 1
    e = entries[0]
    assert (e.dimension, e.capacity) == (Dimension.API_REQUEST_PER_S, 1200.0)
    assert e.conditions == (
        "error rate 0.50%; threshold rate<0.01; p95 duration 98.5 ms; max virtual users 100"
    )
    assert e.source.title == "k6 run on 2026-12-19"


def test_k6_handle_summary_records_failed_threshold() -> None:
    (e,) = parse_k6_summary(read("k6_handle_summary.json"), API, RUN)
    assert e.capacity == pytest.approx(499.9)
    assert e.conditions == (
        "error rate 2.00%; threshold rate<0.01 failed; p95 duration 210.2 ms; duration 60.0125 s"
    )


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("{", "not valid JSON"),
        ("[1]", "no metrics"),
        ('{"metrics": {}}', "http_reqs rate"),
        ('{"metrics": {"http_reqs": {"values": {"rate": true}}}}', "http_reqs rate"),
        ('{"metrics": {"http_reqs": {"values": 3}}}', "http_reqs rate"),
        ('{"metrics": {"http_reqs": 3}}', "http_reqs rate"),
        ("[" * 100_000 + "]" * 100_000, "not valid JSON|no metrics"),
    ],
)
def test_k6_errors(text: str, fragment: str) -> None:
    with pytest.raises(BenchmarkImportError, match=fragment):
        parse_k6_summary(text, API, RUN)


def test_k6_minimal_summary_has_no_conditions() -> None:
    text = json.dumps({"metrics": {"http_reqs": {"rate": 10}}, "state": {"x": 1}})
    (e,) = parse_k6_summary(text, API, RUN)
    assert (e.capacity, e.conditions) == (10.0, None)


def test_jmeter_results_file() -> None:
    (e,) = parse_jmeter_csv(read("jmeter_results.jtl.csv"), API, RUN)
    # Four samples from the first start to the last end (1.5 s + 0.5 s).
    assert e.capacity == pytest.approx(4 / 2.0)
    assert e.conditions == "samples 4; error rate 25.00%; duration 2 s; max threads 4"
    assert e.source.title == "jmeter run on 2026-12-19"


def test_jmeter_summary_report_total_row() -> None:
    (e,) = parse_jmeter_csv(read("jmeter_summary_report.csv"), API, RUN)
    assert e.capacity == pytest.approx(1000.0)
    assert e.conditions == "samples 60000; error rate 0.23%"


def test_jmeter_single_row_report_per_minute() -> None:
    text = "\ufeffLabel,Throughput\nGET /a,120/min\n"
    (e,) = parse_jmeter_csv(text, API, RUN)
    assert e.capacity == pytest.approx(2.0)


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("", "empty"),
        ("a,b\n1,2\n", "not JMeter results"),
        ("timeStamp,elapsed\n", "no samples"),
        ("timeStamp,elapsed\n1000,0\n", "cover no time"),
        ("timeStamp,elapsed\nsoon,1\n", "not a number"),
        ("Label,Throughput\na,1/sec\nb,2/sec\n", "no TOTAL row"),
        ("Label,Throughput\nTOTAL,fast\n", "not a rate"),
    ],
)
def test_jmeter_errors(text: str, fragment: str) -> None:
    with pytest.raises(BenchmarkImportError, match=fragment):
        parse_jmeter_csv(text, API, RUN)


def test_jmeter_short_rows_are_skipped() -> None:
    text = "timeStamp,elapsed,success\n1000,500,true\n1500\n2000,500,true\n"
    (e,) = parse_jmeter_csv(text, API, RUN)
    assert e.capacity == pytest.approx(2 / 1.5)


def test_bad_match_and_oversized_output_refused() -> None:
    with pytest.raises(BenchmarkImportError, match=r"match\.provider"):
        parse_pgbench(read("pgbench_tpcb.txt"), {"type": "aws_db_instance"}, RUN)
    with pytest.raises(BenchmarkImportError, match="longer than"):
        parse_k6_summary(" " * (MAX_IMPORT_CHARS + 1), API, RUN)
    with pytest.raises(BenchmarkImportError, match="above zero"):
        make_entry("k6", Dimension.API_REQUEST_PER_S, float("nan"), API, RUN, "")


def test_jmeter_unreadable_csv() -> None:
    with pytest.raises(BenchmarkImportError, match="could not be read"):
        parse_jmeter_csv('Label,Throughput\n"' + "x" * 200_000 + '",1\n', API, RUN)
