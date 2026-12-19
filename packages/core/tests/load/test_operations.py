from __future__ import annotations

import pytest

from stackweight.load.operations import (
    DIMENSION_UNITS,
    Dimension,
    Operation,
    amount_kind,
    dimension_of,
    is_operation,
)


def test_custom_operation_names() -> None:
    assert Operation.custom("render") == "custom:render"
    with pytest.raises(ValueError, match="lower case"):
        Operation.custom("Render")
    assert is_operation("custom:render")
    assert not is_operation("custom:")
    assert not is_operation("render")


@pytest.mark.parametrize(
    ("op", "kind", "dimension"),
    [
        ("api_request", "count", Dimension.API_REQUEST_PER_S),
        ("db_write", "count", Dimension.DB_WRITE_PER_S),
        ("bytes_in", "bytes", Dimension.NETWORK_BPS),
        ("bytes_out", "bytes", Dimension.NETWORK_BPS),
        ("bytes_stored", "bytes", Dimension.STORAGE_BYTES),
        ("log_bytes", "bytes", Dimension.LOG_BYTES_PER_S),
        ("cpu_ms", "ms", Dimension.CPU_MS_PER_S),
        ("function_ms", "ms", Dimension.FUNCTION_MS_PER_S),
        ("memory_mb", "count", Dimension.MEMORY_MB),
        ("db_connection", "count", Dimension.CONNECTIONS),
        ("custom:render", "count", "custom:render_per_s"),
    ],
)
def test_kind_and_dimension(op: str, kind: str, dimension: str) -> None:
    assert amount_kind(op) == kind
    assert dimension_of(op) == dimension


def test_every_operation_has_a_dimension_with_a_unit() -> None:
    for op in Operation:
        dimension = dimension_of(op)
        assert isinstance(dimension, Dimension)
        assert DIMENSION_UNITS[dimension]
    assert set(DIMENSION_UNITS) == set(Dimension)


def test_unknown_operation_rejected() -> None:
    with pytest.raises(ValueError, match="unknown operation"):
        amount_kind("teleport")
    with pytest.raises(ValueError, match="unknown operation"):
        dimension_of("teleport")
