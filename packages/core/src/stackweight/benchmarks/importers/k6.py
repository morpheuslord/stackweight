"""k6 JSON summary to API request capacity.

Accepts both the ``--summary-export`` file and the data passed to ``handleSummary``. The
``http_reqs`` rate becomes ``api_request_per_s``; the conditions record the run's error rate
(``http_req_failed``), its thresholds and the 95th percentile request duration, because a
request rate is only a capacity at the error level it was measured at.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date
from typing import Any

from stackweight.benchmarks.importers.common import BenchmarkImportError, check_size, make_entry
from stackweight.benchmarks.model import BenchmarkEntry
from stackweight.load.operations import Dimension
from stackweight.models.values import JSONValue

__all__ = ["parse_k6_summary"]


def _values(metric: Any) -> dict[str, Any]:  # noqa: ANN401
    if not isinstance(metric, dict):
        return {}
    values = metric.get("values", metric)
    return values if isinstance(values, dict) else {}


def _number(values: Mapping[str, Any], *keys: str) -> float | None:
    for key in keys:
        value = values.get(key)
        if isinstance(value, int | float) and not isinstance(value, bool):
            return float(value)
    return None


def _thresholds(metric: Any) -> list[str]:  # noqa: ANN401
    if not isinstance(metric, dict) or not isinstance(metric.get("thresholds"), dict):
        return []
    out: list[str] = []
    for expression, state in sorted(metric["thresholds"].items()):
        if isinstance(state, dict) and isinstance(state.get("ok"), bool):
            out.append(f"threshold {expression} {'passed' if state['ok'] else 'failed'}")
        else:
            out.append(f"threshold {expression}")
    return out


def parse_k6_summary(
    json_text: str, match: Mapping[str, JSONValue], retrieved: date
) -> list[BenchmarkEntry]:
    """Read a k6 summary.

    Args:
        json_text: The summary JSON.
        match: The tested configuration.
        retrieved: The run date.

    Returns:
        One ``api_request_per_s`` entry.

    Raises:
        BenchmarkImportError: When the JSON is not a k6 summary with an ``http_reqs`` rate.
    """
    check_size(json_text, "k6")
    try:
        data = json.loads(json_text)
    except (ValueError, RecursionError):
        msg = "the k6 summary is not valid JSON"
        raise BenchmarkImportError(msg) from None
    metrics = data.get("metrics") if isinstance(data, dict) else None
    if not isinstance(metrics, dict):
        msg = "the k6 summary has no metrics"
        raise BenchmarkImportError(msg)
    rate = _number(_values(metrics.get("http_reqs")), "rate")
    if rate is None:
        msg = "the k6 summary has no http_reqs rate"
        raise BenchmarkImportError(msg)
    failed = metrics.get("http_req_failed")
    parts: list[str] = []
    error_rate = _number(_values(failed), "rate", "value")
    if error_rate is not None:
        parts.append(f"error rate {error_rate * 100:.2f}%")
    parts += _thresholds(failed)
    p95 = _number(_values(metrics.get("http_req_duration")), "p(95)")
    if p95 is not None:
        parts.append(f"p95 duration {p95:.1f} ms")
    vus = _number(_values(metrics.get("vus_max")), "max", "value")
    if vus is not None:
        parts.append(f"max virtual users {vus:g}")
    state = data.get("state")
    if isinstance(state, dict):
        duration = _number(state, "testRunDurationMs")
        if duration is not None:
            parts.append(f"duration {duration / 1000:g} s")
    conditions = "; ".join(parts)
    return [make_entry("k6", Dimension.API_REQUEST_PER_S, rate, match, retrieved, conditions)]
