from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from stackweight.benchmarks.model import BenchmarkEntry, CapacityFigure, SourceRef
from stackweight.benchmarks.source import (
    BenchmarkLoadError,
    LayeredBenchmarks,
    LibraryBenchmarks,
    load_entries,
)
from stackweight.load.operations import Dimension
from stackweight.models.values import Unknown
from stackweight.pricing.source import InstanceSpec

from .conftest import make_resource

SPEC = InstanceSpec(vcpu=2, memory_gib=4, network_gbps=5, ebs_mbps=None)


def entry(**overrides: object) -> BenchmarkEntry:
    data: dict[str, object] = {
        "id": "project.db.writes",
        "match": {"provider": "aws", "type": "aws_db_instance"},
        "dimension": "db_write_per_s",
        "capacity": 777,
        "unit": "ops/s",
        "method": "user_measured",
        "source": {"title": "pgbench run on 2026-12-01", "retrieved": "2026-12-01"},
    }
    data.update(overrides)
    return BenchmarkEntry.model_validate(data)


def test_most_specific_match_wins(library: LibraryBenchmarks) -> None:
    db = make_resource("aws_db_instance", instance_class="db.t3.medium")
    figure = library.capacity(db, Dimension.DB_WRITE_PER_S, None)
    # Two entries match three keys; the newer retrieval date wins over the older one.
    assert figure is not None
    assert (figure.entry_id, figure.value) == ("fixture-only.aws.db.writes.t3-medium-newer", 450)
    other = make_resource("aws_db_instance", instance_class="db.r6g.large")
    assert library.capacity(other, Dimension.DB_WRITE_PER_S, None).entry_id == (  # type: ignore[union-attr]
        "fixture-only.aws.db.writes.generic"
    )


def test_unknown_attribute_does_not_match_specific_entry(library: LibraryBenchmarks) -> None:
    db = make_resource("aws_db_instance", instance_class=None)
    figure = library.capacity(db, Dimension.DB_WRITE_PER_S, None)
    assert figure is not None and figure.entry_id == "fixture-only.aws.db.writes.generic"


def test_project_entry_overrides_library(library: LibraryBenchmarks) -> None:
    layered = LayeredBenchmarks([entry()], library)
    db = make_resource("aws_db_instance", instance_class="db.t3.medium")
    figure = layered.capacity(db, Dimension.DB_WRITE_PER_S, None)
    assert figure is not None
    assert (figure.entry_id, figure.method, figure.value) == (
        "project.db.writes",
        "user_measured",
        777,
    )
    # Dimensions the project did not measure fall through to the library.
    s3 = make_resource("aws_s3_bucket")
    assert (
        layered.capacity(s3, Dimension.OBJECT_PUT_PER_S, None).entry_id
        == "fixture-only.aws.s3.puts"
    )  # type: ignore[union-attr]


def test_derived_cpu_capacity_from_vcpu(library: LibraryBenchmarks) -> None:
    ec2 = make_resource("aws_instance", instance_type="t3.medium")
    figure = library.capacity(ec2, Dimension.CPU_MS_PER_S, SPEC)
    assert figure == CapacityFigure(
        value=1600,
        entry_id="fixture-only.aws.ec2.cpu",
        method="derived",
        source=figure.source if figure else None,  # type: ignore[arg-type]
        unit="ms/s",
        scope="per_resource",
    )


def test_formula_without_spec_is_unknown(library: LibraryBenchmarks) -> None:
    ec2 = make_resource("aws_instance")
    assert library.capacity(ec2, Dimension.CPU_MS_PER_S, None) is None
    found = library.lookup(ec2, Dimension.CPU_MS_PER_S, None)
    assert isinstance(found, Unknown)
    assert found.reasons == {
        "benchmark fixture-only.aws.ec2.cpu: no instance specification for this resource"
    }


def test_no_match_returns_none(library: LibraryBenchmarks) -> None:
    lb = make_resource("aws_lb")
    assert library.capacity(lb, Dimension.API_REQUEST_PER_S, None) is None
    assert library.lookup(lb, Dimension.API_REQUEST_PER_S, None) == Unknown.of(
        "no benchmark for aws_lb on api_request_per_s"
    )
    layered = LayeredBenchmarks([], library)
    assert layered.lookup(lb, Dimension.API_REQUEST_PER_S, None) == Unknown.of(
        "no benchmark for aws_lb on api_request_per_s"
    )


class PlainSource:
    """A source with only ``capacity``, as the protocol requires."""

    def __init__(self, figure: CapacityFigure | None) -> None:
        self.figure = figure

    def capacity(self, resource, dimension, spec):  # type: ignore[no-untyped-def]
        return self.figure


def test_layered_over_plain_source() -> None:
    lb = make_resource("aws_lb")
    assert LayeredBenchmarks([], PlainSource(None)).lookup(
        lb, Dimension.API_REQUEST_PER_S, None
    ) == Unknown.of("no benchmark for aws_lb on api_request_per_s")
    figure = CapacityFigure(
        value=1,
        entry_id="x",
        method="user_measured",
        source=SourceRef(title="t", retrieved=date(2026, 1, 1)),
        unit="ops/s",
        scope="per_resource",
    )
    assert (
        LayeredBenchmarks([], PlainSource(figure)).capacity(lb, Dimension.API_REQUEST_PER_S, None)
        == figure
    )


def test_region_and_attribute_keys() -> None:
    lib = LibraryBenchmarks(
        [entry(id="a", match={"provider": "aws", "type": "aws_db_instance", "region": "eu-west-1"})]
    )
    assert lib.capacity(make_resource("aws_db_instance"), Dimension.DB_WRITE_PER_S, None)
    assert (
        lib.capacity(
            make_resource("aws_db_instance", region="us-east-1"), Dimension.DB_WRITE_PER_S, None
        )
        is None
    )
    assert (
        lib.capacity(make_resource("aws_db_instance", region=None), Dimension.DB_WRITE_PER_S, None)
        is None
    )
    lib2 = LibraryBenchmarks(
        [entry(id="b", match={"provider": "aws", "type": "aws_db_instance", "engine": "postgres"})]
    )
    assert lib2.capacity(make_resource("aws_db_instance"), Dimension.DB_WRITE_PER_S, None) is None


@pytest.mark.parametrize(
    ("formula", "attrs", "fragment"),
    [
        ("spec.vcpu * 0.0", {}, "not a capacity"),
        ("attrs.size > 1", {"size": 2}, "not a capacity"),
        ("attrs.size * 2.0", {"size": None}, "not known"),
        ("attrs.missing * 2.0", {}, "benchmark f:"),
    ],
)
def test_formula_problems_are_unknown(
    formula: str, attrs: dict[str, object], fragment: str
) -> None:
    lib = LibraryBenchmarks(
        [
            entry(
                id="f",
                capacity=None,
                formula=formula,
                method="derived",
                source={"title": "t", "url": "https://example.com", "retrieved": "2026-01-01"},
            )
        ]
    )
    found = lib.lookup(make_resource("aws_db_instance", **attrs), Dimension.DB_WRITE_PER_S, SPEC)
    assert isinstance(found, Unknown)
    assert fragment in found.reason_text()


def test_entry_without_source_rejected() -> None:
    with pytest.raises(ValidationError, match="source"):
        BenchmarkEntry.model_validate(
            {
                "id": "x",
                "match": {"provider": "aws", "type": "aws_s3_bucket"},
                "dimension": "object_put_per_s",
                "capacity": 1,
                "unit": "ops/s",
                "method": "vendor_documented",
            }
        )
    with pytest.raises(ValidationError, match=r"needs source\.url"):
        entry(method="vendor_documented")
    with pytest.raises(ValidationError):
        entry(source={"title": "t"})


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"capacity": None}, "either capacity or formula"),
        ({"formula": "spec.vcpu"}, "either capacity or formula"),
        ({"capacity": None, "formula": "spec.vcpu"}, "method 'derived'"),
        (
            {
                "method": "derived",
                "source": {"title": "t", "url": "https://e.com", "retrieved": "2026-01-01"},
            },
            "method 'derived'",
        ),
        ({"capacity": 0}, "above zero"),
        ({"capacity": float("inf")}, "above zero"),
        ({"id": "Bad Id"}, "id must be"),
        ({"match": {"type": "aws_s3_bucket"}}, "match.provider"),
        ({"match": {"provider": "aws"}}, "match.type"),
        ({"dimension": "teleports_per_s"}, "dimension"),
        ({"colour": "red"}, "Extra"),
    ],
)
def test_entry_validation(overrides: dict[str, object], fragment: str) -> None:
    with pytest.raises(ValidationError, match=fragment):
        entry(**overrides)


@pytest.mark.parametrize(
    ("formula", "fragment"),
    [("usage.x * 2", "only spec and attrs"), ("spec.vcpu *", "formula:")],
)
def test_formula_checked_when_loaded(formula: str, fragment: str) -> None:
    with pytest.raises(ValidationError, match=fragment):
        entry(
            capacity=None,
            formula=formula,
            method="derived",
            source={"title": "t", "url": "https://e.com", "retrieved": "2026-01-01"},
        )


def test_load_entries_reports_every_problem() -> None:
    text = """
- id: a
  match: {provider: aws, type: t}
  dimension: db_write_per_s
  capacity: 1
  unit: ops/s
  method: user_measured
  source: {title: t, retrieved: 2026-01-01}
- {id: b, dimension: db_write_per_s}
"""
    with pytest.raises(BenchmarkLoadError) as info:
        load_entries(text, "f.yaml")
    wheres = [where for where, _ in info.value.issues]
    assert "f.yaml[1].match" in wheres
    assert "f.yaml[1]" not in wheres
    assert str(info.value).startswith("f.yaml[1].")
    assert load_entries("") == []
    with pytest.raises(BenchmarkLoadError, match="list of entries"):
        load_entries("a: 1")
    with pytest.raises(BenchmarkLoadError, match="entries"):
        load_entries("- [1")


def test_duplicate_ids_rejected() -> None:
    with pytest.raises(BenchmarkLoadError, match="more than one"):
        LibraryBenchmarks([entry(), entry()])


def test_load_dir_reads_nested_files_and_reports_errors(tmp_path: Path) -> None:
    (tmp_path / "aws").mkdir()
    (tmp_path / "aws" / "a.yaml").write_text(
        "- {id: a, match: {provider: aws, type: t}, dimension: db_write_per_s, capacity: 1,"
        " unit: ops/s, method: user_measured, source: {title: t, retrieved: 2026-01-01}}\n"
    )
    (tmp_path / "notes.txt").write_text("ignored")
    lib = LibraryBenchmarks.load_dir(tmp_path)
    assert [e.id for e in lib.entries] == ["a"]
    (tmp_path / "b.yaml").write_text("- {id: b}\n")
    with pytest.raises(BenchmarkLoadError) as info:
        LibraryBenchmarks.load_dir(tmp_path)
    assert all(where.startswith(f"{tmp_path.name}/b.yaml[0]") for where, _ in info.value.issues)
    assert LibraryBenchmarks.load_dir(tmp_path / "missing").entries == []


def test_builtin_library_loads() -> None:
    lib = LibraryBenchmarks.load_builtin()
    assert all(e.method != "user_measured" for e in lib.entries)


def test_benchmark_load_error_summary() -> None:
    assert str(BenchmarkLoadError([])) == "invalid benchmark entries"
    assert str(BenchmarkLoadError([("a", "x"), ("b", "y")])) == "a: x (and 1 more)"
