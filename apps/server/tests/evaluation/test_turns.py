"""One person at a large stack doesn't keep everybody else waiting."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Iterable
from pathlib import Path

import httpx
import pytest
from dramatiq.brokers.stub import StubBroker
from fastapi import FastAPI
from server_support.actors import Actor, client_for, services
from server_support.scans import parsed_stack, stored_scan
from server_support.serving import serving
from server_support.world import ProjectWorld, build_project_world

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.models.parsed_stack import ParsedStack
from stackweight_server.evaluation.evaluator import EvaluationInputs, EvaluationOutput
from stackweight_server.evaluation.scenario import ScenarioSpec
from stackweight_server.evaluation.turns import CallerGone, Turns
from stackweight_server.jobs.runtime import default_evaluator
from stackweight_server.main import create_app
from stackweight_server.settings import Settings


async def until(ready: object) -> None:
    for _ in range(500):
        if ready():  # type: ignore[operator]
            return
        await asyncio.sleep(0.01)
    raise AssertionError("it never came to that")


async def here() -> bool:
    return False


async def test_a_caller_never_has_every_worker() -> None:
    turns = Turns(3)
    running: list[str] = []
    done = asyncio.Event()

    async def work(caller: str) -> None:
        async with turns.turn(caller, here):
            running.append(caller)
            await done.wait()

    tasks = [asyncio.create_task(work("a")) for _ in range(5)]
    await until(lambda: len(running) == 2)
    tasks.append(asyncio.create_task(work("b")))
    await until(lambda: "b" in running)
    assert running == ["a", "a", "b"]
    done.set()
    await asyncio.gather(*tasks)
    assert running.count("a") == 5
    assert not turns._callers


async def test_who_has_gone_loses_the_turn() -> None:
    turns = Turns(1)
    left = False

    async def gone() -> bool:
        return left

    async def wait() -> None:
        async with turns.turn("a", gone):
            raise AssertionError("nobody is there")

    async with turns.turn("a"):
        waiting = asyncio.create_task(wait())
        await asyncio.sleep(0.05)
        left = True
        with pytest.raises(CallerGone):
            await waiting
    with pytest.raises(CallerGone):  # nor when it is free at once
        await wait()
    async with asyncio.timeout(1), turns.turn("a", here):
        pass


async def test_an_error_gives_the_turn_back() -> None:
    turns = Turns(1)
    with pytest.raises(ZeroDivisionError):
        async with turns.turn("a"):
            raise ZeroDivisionError
    async with asyncio.timeout(1), turns.turn("a"):
        pass


class Slow:
    """The usual evaluator, which stops at the scenarios with a scale until it may go on."""

    def __init__(self, settings: Settings) -> None:
        self.inner = default_evaluator(settings)
        self.engine_id = "slow/1"
        self.begun: list[float] = []
        self.go_on = threading.Event()

    def can_sweep(self, inputs: EvaluationInputs) -> bool:
        return False

    def snapshot_ids(self, providers: Iterable[str]) -> dict[str, str]:
        return self.inner.snapshot_ids(providers)

    def evaluate(
        self,
        stack: ParsedStack,
        scenario: ScenarioSpec,
        adjustments: PricingAdjustments,
        inputs: EvaluationInputs,
        *,
        with_sweep: bool,
        progress: object = None,
    ) -> EvaluationOutput:
        scale = scenario.load_inputs.scale
        self.begun.append(scale)
        if scale != 1:
            assert self.go_on.wait(20)
        return self.inner.evaluate(stack, scenario, adjustments, inputs, with_sweep=with_sweep)


@pytest.fixture
def settings_overrides() -> dict[str, object]:
    return {"eval_workers": 2}


@pytest.fixture
def slow(settings: Settings) -> Slow:
    return Slow(settings)


@pytest.fixture
async def app(settings: Settings, broker: StubBroker, slow: Slow) -> AsyncIterator[FastAPI]:
    application = create_app(settings, broker=broker, evaluator=slow)  # type: ignore[arg-type]
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def world(app: FastAPI) -> ProjectWorld:
    return await build_project_world(app)


async def test_edits_that_were_typed_over_are_not_evaluated(
    app: FastAPI, world: ProjectWorld, slow: Slow, tmp_path: Path
) -> None:
    assert world.project is not None
    scan, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))
    path = f"/api/v1/scans/{scan.id}/evaluate"

    def edit(http: httpx.AsyncClient, base: str, scale: float) -> asyncio.Task[httpx.Response]:
        body = {"load_inputs": {"scale": scale}}
        return asyncio.create_task(http.post(base + path, json=body))

    async with serving(app) as base, _over_http(world.owner) as http:
        first = edit(http, base, 2)
        await until(lambda: slow.begun == [2])
        typed_over = edit(http, base, 3)
        await until(lambda: _waiting(app) == 2)
        typed_over.cancel()  # as the browser does when the next edit comes
        await until(lambda: _waiting(app) == 1)
        last = edit(http, base, 4)
        async with client_for(app, world.viewer) as other:
            answer = await other.post(path, json={})
        assert answer.status_code == 200, answer.text
        assert slow.begun == [2, 1]  # somebody else's, while the first still runs
        slow.go_on.set()
        assert [(await task).status_code for task in (first, last)] == [200, 200]
    assert slow.begun == [2, 1, 4]


def _waiting(app: FastAPI) -> int:
    return sum(known for _, known in services(app).eval_turns._callers.values())


def _over_http(actor: Actor) -> httpx.AsyncClient:
    from stackweight_server.auth.cookies import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE

    cookies = f"{SESSION_COOKIE}={actor.token}; {CSRF_COOKIE}={actor.csrf}"
    return httpx.AsyncClient(headers={CSRF_HEADER: actor.csrf, "Cookie": cookies}, timeout=30)
