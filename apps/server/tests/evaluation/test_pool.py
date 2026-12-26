"""The evaluation pool recovers after one of its processes dies."""

import functools
import logging
import multiprocessing
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

import pytest
from server_support.crash import answer, crash, misfit, refuse

from stackweight_server.evaluation.store import EngineStopped, Evaluations
from stackweight_server.evaluation.worker import EvaluationPool, exit_description


def _executor() -> ProcessPoolExecutor:
    return ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"))


@pytest.fixture
def pool() -> Iterator[EvaluationPool]:
    made = EvaluationPool(_executor)
    yield made
    made.shutdown(wait=True)


def test_recover_replaces_a_broken_executor_once(
    pool: EvaluationPool, caplog: pytest.LogCaptureFixture
) -> None:
    assert pool.submit(answer, 1).result(timeout=60) == 1
    failed = pool.current
    with pytest.raises(BrokenProcessPool):
        pool.submit(crash).result(timeout=60)
    assert pool.broken
    with caplog.at_level(logging.ERROR):
        assert pool.recover(failed) is True
    assert pool.recover(failed) is False  # a second caller of the same breakage
    assert pool.restarts == 1
    assert not pool.broken
    assert "exited with code 137" in caplog.text
    assert pool.submit(answer, 2).result(timeout=60) == 2


def test_an_error_of_one_evaluation_leaves_the_pool_alone(pool: EvaluationPool) -> None:
    before = pool.current
    # Python cannot make a DefinitionError again from its message, so it goes over as text.
    with pytest.raises(RuntimeError, match=r"DefinitionError: driver_values\.x: no such driver"):
        pool.submit(misfit).result(timeout=60)
    with pytest.raises(ValueError, match="no"):
        pool.submit(refuse).result(timeout=60)
    assert pool.submit(answer, 4).result(timeout=60) == 4
    assert pool.current is before
    assert not pool.broken


def test_exit_description() -> None:
    assert exit_description(-9) == "killed by SIGKILL"
    assert exit_description(1) == "exited with code 1"
    assert exit_description(None) == "still running"
    assert exit_description(-200) == "killed by signal 200"


async def test_call_retries_once_then_stops(pool: EvaluationPool) -> None:
    runner = Evaluations(db=None, evaluator=None, executor=pool)  # type: ignore[arg-type]
    assert await runner._call(functools.partial(answer, 5)) == 5
    with pytest.raises(EngineStopped):
        await runner._call(crash)
    assert pool.restarts == 2  # once before the retry, once after it failed again
    assert pool.submit(answer, 3).result(timeout=60) == 3


async def test_plain_process_pool_breakage_is_reported() -> None:
    executor = _executor()
    runner = Evaluations(db=None, evaluator=None, executor=executor)  # type: ignore[arg-type]
    try:
        with pytest.raises(EngineStopped):
            await runner._call(crash)
    finally:
        executor.shutdown(wait=True)
