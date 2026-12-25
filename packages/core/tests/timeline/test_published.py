"""The load model against load tests that others published.

The differences are part of the accuracy page. These tests keep the page true: a change of the
model that moves one, for better or worse, has to be written there too.
"""

from __future__ import annotations

import statistics

import pytest
from support.published import ERP, NGINX, ErpPoint, erp_time_ms, nginx_most


@pytest.mark.parametrize("point", ERP, ids=lambda p: f"{p.processes} processes, {p.users} users")
def test_response_times_of_an_erp_system(point: ErpPoint) -> None:
    assert erp_time_ms(point) / point.measured_ms - 1 == pytest.approx(point.off, abs=0.01)


@pytest.mark.parametrize(("what", "size", "cpus", "measured", "off"), NGINX)
def test_the_most_requests_of_a_web_server(
    what: str, size: int, cpus: int, measured: int, off: float
) -> None:
    assert nginx_most(size, cpus) / measured - 1 == pytest.approx(off, abs=0.01), what


def test_most_of_them_are_near() -> None:
    sizes = [abs(p.off) for p in ERP] + [abs(row[-1]) for row in NGINX]
    assert statistics.median(sizes) < 0.07
