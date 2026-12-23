import asyncio

import pytest
import redis as redis_sync

from stackweight.load.sweep import Sweep, SweepPoint
from stackweight.progress import Progress
from stackweight_server.evaluation.progress import (
    BlockingReporter,
    ProgressTarget,
    SweepSink,
    ThreadReporter,
    partial_event,
    progress_event,
)
from stackweight_server.jobs.events import ScanEvent

TARGET = ProgressTarget("sw:evalprogress:user:1:tok", 60)


def test_progress_event_carries_step_counts_and_time_left() -> None:
    event = progress_event(Progress("sweep", 6, 20, 0.351234), 12.345)
    assert event.stage == "evaluating"
    assert event.message == "Load sweep: point 7 of 20"
    assert (event.step, event.done, event.total) == ("sweep", 6, 20)
    assert event.progress == 0.3512
    assert event.eta_seconds == 12.3


def test_one_step_stages_carry_no_counts() -> None:
    event = progress_event(Progress("load", 1, 1, 1.2), None)
    assert event.done is None and event.total is None and event.eta_seconds is None
    assert event.progress == 1.0


class FakeEvents:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[str, ScanEvent, int | None]] = []
        self.fail = fail

    async def publish_to(
        self, stream: str, event: ScanEvent, *, retention_seconds: int | None = None
    ) -> None:
        if self.fail:
            raise ConnectionError("down")
        self.sent.append((stream, event, retention_seconds))


@pytest.mark.parametrize("fail", [False, True])
async def test_thread_reporter_publishes_from_a_thread_and_drains(fail: bool) -> None:
    events = FakeEvents(fail)
    reporter = ThreadReporter(asyncio.get_running_loop(), events, TARGET)  # type: ignore[arg-type]

    def engine() -> None:
        reporter(Progress("scenario", 0, 1, 0.0))
        reporter(Progress("scenario", 1, 1, 0.1))
        reporter(Progress("sweep", 0, 20, 0.1))

    await asyncio.to_thread(engine)
    await reporter.drain()
    if fail:
        assert events.sent == []
    else:
        assert [e.step for _s, e, _r in events.sent] == ["scenario", "scenario", "sweep"]
        assert {(s, r) for s, _e, r in events.sent} == {(TARGET.stream, 60)}


class FakeRedis:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[str] = []

    def pipeline(self, transaction: bool = True) -> "FakeRedis":
        return self

    def __enter__(self) -> "FakeRedis":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def set(self, key: str, value: str, ex: int) -> None:
        self.calls.append(f"set {key} {ex}")

    def publish(self, channel: str, value: str) -> None:
        self.calls.append(f"publish {channel}")

    def execute(self) -> None:
        if self.fail:
            raise redis_sync.ConnectionError("down")


def test_blocking_reporter_publishes_and_stops_after_a_failure() -> None:
    client = FakeRedis()
    BlockingReporter(client, TARGET)(Progress("sweep", 0, 20, 0.0))  # type: ignore[arg-type]
    assert client.calls == [f"set {TARGET.stream}:last 60", f"publish {TARGET.stream}:events"]
    broken = FakeRedis(fail=True)
    reporter = BlockingReporter(broken, TARGET)  # type: ignore[arg-type]
    reporter(Progress("sweep", 0, 20, 0.0))
    reporter(Progress("pricing", 0, 20, 0.5))
    assert len(broken.calls) == 2  # the second report is not tried


def _coarse() -> Sweep:
    return Sweep(
        points=[
            SweepPoint(scale=s, total_usd=None, util_peak={"a|cpu_ms_per_s": s / 10})
            for s in (0.1, 1.0, 5.0)
        ]
    )


def test_partial_event_carries_the_first_points() -> None:
    event = partial_event(_coarse(), 0.42)
    assert (event.stage, event.step) == ("evaluating", "sweep")
    assert event.message == "Load sweep: first 3 points ready"
    assert event.progress == 0.42
    assert event.sweep == _coarse()
    assert ScanEvent.model_validate_json(event.model_dump_json()).sweep == _coarse()


async def test_thread_reporter_sends_partial_sweeps_unthrottled() -> None:
    events = FakeEvents()
    reporter = ThreadReporter(asyncio.get_running_loop(), events, TARGET)  # type: ignore[arg-type]
    assert isinstance(reporter, SweepSink)

    def engine() -> None:
        reporter(Progress("sweep", 0, 20, 0.5))
        reporter(Progress("sweep", 1, 20, 0.52))  # throttled away
        reporter.partial(_coarse())

    await asyncio.to_thread(engine)
    await reporter.drain()
    sent = [e for _s, e, _r in events.sent]
    assert [e.sweep is not None for e in sent] == [False, True]
    assert sent[-1].progress == 0.52


def test_blocking_reporter_sends_partial_sweeps() -> None:
    client = FakeRedis()
    reporter = BlockingReporter(client, TARGET)  # type: ignore[arg-type]
    assert isinstance(reporter, SweepSink)
    reporter.partial(_coarse())
    assert client.calls == [f"set {TARGET.stream}:last 60", f"publish {TARGET.stream}:events"]
