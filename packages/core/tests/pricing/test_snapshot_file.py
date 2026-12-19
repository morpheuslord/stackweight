import gzip
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from stackweight.pricing.errors import SnapshotCorrupt
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import MAX_LINE_BYTES, read_snapshot, write_snapshot

WHEN = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)


def row(sku: str, price: str = "0.0416", **kw: object) -> PriceRow:
    data: dict[str, object] = {
        "provider": "aws",
        "service": "AmazonEC2",
        "sku": sku,
        "region": "us-east-1",
        "unit": "Hrs",
        "usd_per_unit": Decimal(price),
        "term": "on_demand",
        "attributes": {"instanceType": "t9.fictional"},
        "effective_from": date(2026, 11, 1),
    }
    data.update(kw)
    return PriceRow.model_validate(data)


ROWS = [
    row("A.1"),
    row("B.1", "0.0000000123"),
    row("C.1", "0.09", unit="GB", tier_start=Decimal(0), tier_end=Decimal(10240)),
    row("C.1", "0.085", unit="GB", tier_start=Decimal(10240)),
]


def lines(path: Path) -> list[bytes]:
    return gzip.decompress(path.read_bytes()).splitlines(keepends=True)


def rewrite(path: Path, raw: list[bytes]) -> None:
    path.write_bytes(gzip.compress(b"".join(raw)))


def test_snapshot_round_trip(tmp_path):
    path = tmp_path / "aws.jsonl.gz"
    header = write_snapshot(ROWS, path, provider="aws", source="aws-bulk-api", created_at=WHEN)
    assert header.format_version == 1
    assert header.row_count == 4
    assert header.created_at == WHEN
    read_header, rows = read_snapshot(path)
    assert read_header == header
    assert list(rows) == ROWS
    assert list(rows) == []  # exhausted


def test_snapshot_is_deterministic(tmp_path):
    a, b = tmp_path / "a.jsonl.gz", tmp_path / "b.jsonl.gz"
    write_snapshot(ROWS, a, provider="aws", source="s", created_at=WHEN)
    write_snapshot(ROWS, b, provider="aws", source="s", created_at=WHEN)
    assert a.read_bytes() == b.read_bytes()


def test_snapshot_keeps_decimals_exact(tmp_path):
    path = tmp_path / "aws.jsonl.gz"
    write_snapshot(ROWS, path, provider="aws", source="s", created_at=WHEN)
    first_row = json.loads(lines(path)[2])
    assert isinstance(first_row["usd_per_unit"], str)
    assert Decimal(first_row["usd_per_unit"]) == Decimal("0.0000000123")


def test_snapshot_created_at_defaults_to_now(tmp_path):
    header = write_snapshot([], tmp_path / "x.gz", provider="aws", source="s")
    assert header.created_at.tzinfo is not None
    assert header.row_count == 0
    _, rows = read_snapshot(tmp_path / "x.gz")
    assert list(rows) == []


def test_snapshot_hash_mismatch_raises(tmp_path):
    path = tmp_path / "aws.jsonl.gz"
    write_snapshot(ROWS, path, provider="aws", source="s", created_at=WHEN)
    raw = lines(path)
    raw[1] = raw[1].replace(b"0.0416", b"0.0001")
    rewrite(path, raw)
    _, rows = read_snapshot(path)
    with pytest.raises(SnapshotCorrupt, match="SHA-256"):
        list(rows)


def test_snapshot_row_count_mismatch_raises(tmp_path):
    path = tmp_path / "aws.jsonl.gz"
    write_snapshot(ROWS, path, provider="aws", source="s", created_at=WHEN)
    raw = lines(path)
    rewrite(path, raw[:-1])
    _, rows = read_snapshot(path)
    with pytest.raises(SnapshotCorrupt, match="3 rows"):
        list(rows)


def test_snapshot_extra_row_raises(tmp_path):
    path = tmp_path / "aws.jsonl.gz"
    write_snapshot(ROWS, path, provider="aws", source="s", created_at=WHEN)
    raw = lines(path)
    rewrite(path, [*raw, raw[-1]])
    _, rows = read_snapshot(path)
    with pytest.raises(SnapshotCorrupt, match="more rows"):
        list(rows)


def test_snapshot_bad_row_raises(tmp_path):
    path = tmp_path / "aws.jsonl.gz"
    write_snapshot(ROWS, path, provider="aws", source="s", created_at=WHEN)
    raw = lines(path)
    raw[1] = b'{"provider": "aws"}\n'
    rewrite(path, raw)
    _, rows = read_snapshot(path)
    with pytest.raises(SnapshotCorrupt, match="row 1 is not a valid price row"):
        list(rows)


def test_snapshot_row_for_other_provider_raises(tmp_path):
    path = tmp_path / "aws.jsonl.gz"
    write_snapshot(ROWS, path, provider="aws", source="s", created_at=WHEN)
    raw = lines(path)
    raw[1] = raw[1].replace(b'"provider":"aws"', b'"provider":"gcp"')
    rewrite(path, raw)
    _, rows = read_snapshot(path)
    with pytest.raises(SnapshotCorrupt, match="is for gcp"):
        list(rows)


def test_snapshot_bad_header_raises(tmp_path):
    path = tmp_path / "x.gz"
    rewrite(path, [b'{"format_version": 2}\n'])
    with pytest.raises(SnapshotCorrupt, match="valid snapshot header"):
        read_snapshot(path)


def test_snapshot_not_gzip_raises(tmp_path):
    path = tmp_path / "x.gz"
    path.write_bytes(b"plain text")
    with pytest.raises(SnapshotCorrupt, match="valid snapshot header"):
        read_snapshot(path)


def test_snapshot_overlong_line_raises(tmp_path):
    path = tmp_path / "aws.jsonl.gz"
    write_snapshot(ROWS, path, provider="aws", source="s", created_at=WHEN)
    raw = lines(path)
    raw[1] = b"x" * (MAX_LINE_BYTES + 10) + b"\n"
    rewrite(path, raw)
    _, rows = read_snapshot(path)
    with pytest.raises(SnapshotCorrupt, match="longer than"):
        list(rows)


def test_snapshot_truncated_gzip_raises(tmp_path):
    path = tmp_path / "aws.jsonl.gz"
    write_snapshot(ROWS * 50, path, provider="aws", source="s", created_at=WHEN)
    data = path.read_bytes()
    path.write_bytes(data[: len(data) - 40])
    _, rows = read_snapshot(path)
    with pytest.raises(SnapshotCorrupt, match="damaged"):
        list(rows)


def test_write_rejects_rows_of_another_provider(tmp_path):
    path = tmp_path / "aws.jsonl.gz"
    with pytest.raises(ValueError, match="gcp"):
        write_snapshot([row("A.1", provider="gcp")], path, provider="aws", source="s")
    assert not path.exists()
    assert list(tmp_path.iterdir()) == []


def test_write_replaces_existing_file_only_when_complete(tmp_path):
    path = tmp_path / "aws.jsonl.gz"
    write_snapshot(ROWS, path, provider="aws", source="s", created_at=WHEN)
    before = path.read_bytes()

    def failing():
        yield ROWS[0]
        raise RuntimeError("source failed")

    with pytest.raises(RuntimeError):
        write_snapshot(failing(), path, provider="aws", source="s", created_at=WHEN)
    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["aws.jsonl.gz"]
