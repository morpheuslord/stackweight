from __future__ import annotations

import io

import pytest

from stackweight.cli.progress_line import ProgressLine, progress_text, show_progress
from stackweight.progress import Progress


class Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_show_progress_needs_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TERM", raising=False)
    assert show_progress(Tty(), quiet=False)
    assert not show_progress(Tty(), quiet=True)
    assert not show_progress(io.StringIO(), quiet=False)
    monkeypatch.setenv("TERM", "dumb")
    assert not show_progress(Tty(), quiet=False)


def test_progress_text() -> None:
    p = Progress("sweep", 6, 20, 0.35)
    assert progress_text(p, None) == "Load sweep: point 7 of 20, 35%"
    assert progress_text(p, 12.0) == "Load sweep: point 7 of 20, 35%, about 10 s left"


def test_line_waits_half_a_second_then_draws_and_clears(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TERM", raising=False)
    stream, clock = Tty(), Clock()
    with ProgressLine(stream, clock=clock) as line:
        assert line.enabled
        line(Progress("sweep", 0, 20, 0.1))
        assert stream.getvalue() == ""  # too early to bother
        clock.now = 1.0
        line(Progress("sweep", 10, 20, 0.5))
        assert "Load sweep: point 11 of 20, 50%" in stream.getvalue()
        assert "about" not in stream.getvalue()  # one second left: not shown
        clock.now = 1.05
        line(Progress("sweep", 11, 20, 0.55))  # throttled
        assert "point 12" not in stream.getvalue()
    assert stream.getvalue().endswith("\r\x1b[2K")


def test_line_off_when_quiet_or_not_a_terminal() -> None:
    stream = io.StringIO()
    with ProgressLine(stream) as line:
        assert line.stage("pricing") is None
        line.show("hello")
        line(Progress("pricing", 1, 2, 0.5))
    assert stream.getvalue() == ""
    with ProgressLine(Tty(), quiet=True) as line:
        assert not line.enabled


def test_stage_callback_reports_one_stage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TERM", raising=False)
    stream, clock = Tty(), Clock()
    line = ProgressLine(stream, clock=clock)
    report = line.stage("pricing")
    assert report is not None
    clock.now = 2.0
    report(312, 500)
    assert "Pricing: 312 of 500 resources, 62%" in stream.getvalue()
    line.close()
