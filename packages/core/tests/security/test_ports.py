"""Sets of ports."""

from __future__ import annotations

import pytest

from stackweight.security.ports import EVERY_PORT, NO_PORT, Ports, answered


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
    assert not NO_PORT


@pytest.mark.parametrize(
    ("asked", "back", "sure", "maybe"),
    [
        ("443", "all", "443", ""),
        ("443", "1024-65535", "443", ""),
        ("443", "32768-65535", "", "443"),
        ("443", "443", "", ""),
        ("53, udp 53", "udp all", "udp 53", ""),
    ],
)
def test_a_reply_goes_back_over_the_same_protocol(
    asked: str, back: str, sure: str, maybe: str
) -> None:
    told = answered(Ports.read(asked), Ports.read(back))
    assert tuple(p.text() for p in told) == (sure, maybe)
