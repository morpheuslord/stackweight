from pathlib import Path

import pytest

RECORDED = Path(__file__).parent.parent / "fixtures" / "pricing" / "recorded"


@pytest.fixture
def recorded() -> Path:
    return RECORDED


class FakeTime:
    """A clock and sleep pair that records waits instead of sleeping."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def fake_time() -> FakeTime:
    return FakeTime()
