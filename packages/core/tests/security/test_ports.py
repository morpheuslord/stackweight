"""Sets of ports."""

from __future__ import annotations

import pytest

from stackweight.security.ports import EPHEMERAL, EVERY_PORT, NO_PORT, Ports


@pytest.mark.parametrize(
    ("text", "again"),
    [
        ("22", "22"),
        ("443, 80", "80, 443"),
        ("80-90, 85-100", "80-100"),
        ("80, 81", "80-81"),
        ("udp 53, 53", "53, udp 53"),
        ("all", "all"),
        ("0-65535", "tcp all"),
    ],
)
def test_ports_are_written_the_same_way_however_they_are_listed(text: str, again: str) -> None:
    assert Ports.read(text).text() == again


def test_they_can_be_laid_over_each_other_and_cut() -> None:
    web, low = Ports.read("80, 443"), Ports.read("1-1023")
    assert (web & low) == web
    assert (low - web).text() == "1-79, 81-442, 444-1023"
    assert not web & Ports.read("udp 80")
    assert (EVERY_PORT - EVERY_PORT) == NO_PORT
    assert EPHEMERAL & EVERY_PORT == EPHEMERAL
    assert not NO_PORT
