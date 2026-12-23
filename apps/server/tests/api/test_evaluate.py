import csv
import io
from collections.abc import AsyncIterator, Iterable
from pathlib import Path

import pytest
from dramatiq.brokers.stub import StubBroker
from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.scans import parsed_stack, queued, stored_scan
from server_support.world import ProjectWorld, build_project_world

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.load.sweep import Sweep, SweepPoint
from stackweight.models.parsed_stack import ParsedStack
from stackweight_server.db.models import Scan, ScenarioRecord
from stackweight_server.evaluation.evaluator import (
    EstimateOnlyEvaluator,
    EvaluationInputs,
    EvaluationOutput,
)
from stackweight_server.evaluation.scenario import ScenarioSpec
from stackweight_server.jobs.evaluate_job import run_evaluate
from stackweight_server.jobs.runtime import JobRuntime, builtin_catalog
from stackweight_server.main import create_app
from stackweight_server.pricing.pg_source import PgPriceSource
from stackweight_server.services.evaluation import CSV_COLUMNS
from stackweight_server.settings import Settings


class SweepingEvaluator:
    """The estimate-only engine plus a fake sweep, standing in for the load engine."""

    engine_id = "sweeping/test"

    def __init__(self, settings: Settings) -> None:
        self.inner = EstimateOnlyEvaluator(
            builtin_catalog(), PgPriceSource(settings.database_url_sync)
        )
        self.calls: list[bool] = []

    def can_sweep(self, inputs: EvaluationInputs) -> bool:
        return True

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
        self.calls.append(with_sweep)
        output = self.inner.evaluate(stack, scenario, adjustments, inputs, with_sweep=False)
        if with_sweep:
            point = SweepPoint(scale=1.0, total_usd=None, util_peak={})
            return output.model_copy(update={"sweep": Sweep(points=[point])})
        return output


@pytest.fixture
async def app(settings: Settings, broker: StubBroker) -> AsyncIterator[FastAPI]:
    application = create_app(settings, broker=broker, evaluator=SweepingEvaluator(settings))
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def world(app: FastAPI) -> ProjectWorld:
    return await build_project_world(app)


@pytest.fixture
async def scan(app: FastAPI, world: ProjectWorld, tmp_path: Path) -> tuple[Scan, ScenarioRecord]:
    return await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]


async def test_viewer_can_inline_evaluate_but_not_save(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    body = {"toggles": {"aws_instance.api": False}}
    async with client_for(app, world.viewer) as http:
        inline = await http.post(f"/api/v1/scans/{scan[0].id}/evaluate", json=body)
        save = await http.post(
            f"/api/v1/scans/{scan[0].id}/scenarios", json={"name": "x", "spec": body}
        )
    assert inline.status_code == 200, inline.text
    result = inline.json()
    assert result["evaluation_id"] is None and result["cached"] is False
    assert result["estimate"]["resource_states"]["aws_instance.api"] == "excluded"
    assert result["unpriced"] == []
    assert save.status_code == 403


async def test_unpriced_items_say_why(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    async with client_for(app, world.viewer) as http:
        saved = (await http.post(f"/api/v1/scenarios/{scan[1].id}/evaluate")).json()
        stored = (await http.get(f"/api/v1/evaluations/{saved['evaluation_id']}")).json()
    notes = {(n["address"], n["component_id"]): n for n in saved["unpriced"]}
    hours = notes[("aws_instance.api", "instance_hours")]
    assert hours["code"] == "prices_not_downloaded"
    assert hours["message"] == "AWS prices have not been downloaded yet."
    assert stored["unpriced"] == saved["unpriced"]


async def test_inline_rejects_unknown_fields(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    async with client_for(app, world.viewer) as http:
        response = await http.post(f"/api/v1/scans/{scan[0].id}/evaluate", json={"nope": 1})
    assert response.status_code == 422


async def test_cached_evaluation_returned_for_same_hash(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    url = f"/api/v1/scenarios/{scan[1].id}/evaluate"
    async with client_for(app, world.viewer) as http:
        first = (await http.post(url)).json()
        second = (await http.post(url)).json()
        inline = (await http.post(f"/api/v1/scans/{scan[0].id}/evaluate", json={})).json()
    assert first["cached"] is False and first["evaluation_id"]
    assert second["cached"] is True
    assert second["evaluation_id"] == first["evaluation_id"]
    assert second["input_hash"] == first["input_hash"]
    assert inline["cached"] is True and inline["evaluation_id"] == first["evaluation_id"]


async def test_sweep_enqueued_and_later_available(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    async with client_for(app, world.viewer) as http:
        evaluated = (await http.post(f"/api/v1/scenarios/{scan[1].id}/evaluate")).json()
    assert evaluated["sweep_status"] == "pending" and evaluated["sweep"] is None
    assert queued(app) == [("evaluate_scenario", (str(scan[1].id), True))]
    await run_evaluate(JobRuntime.from_services(services(app)), scan[1].id, with_sweep=True)
    async with client_for(app, world.viewer) as http:
        stored = await http.get(f"/api/v1/evaluations/{evaluated['evaluation_id']}")
        again = (await http.post(f"/api/v1/scenarios/{scan[1].id}/evaluate")).json()
    assert stored.status_code == 200
    assert stored.json()["sweep"]["points"][0]["scale"] == 1.0
    assert again["sweep_status"] == "ready" and again["cached"] is True


async def test_evaluation_hidden_from_other_org(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    async with client_for(app, world.viewer) as http:
        evaluated = (await http.post(f"/api/v1/scenarios/{scan[1].id}/evaluate")).json()
    async with client_for(app, world.other_admin) as http:
        stored = await http.get(f"/api/v1/evaluations/{evaluated['evaluation_id']}")
        run = await http.post(f"/api/v1/scenarios/{scan[1].id}/evaluate")
    assert stored.status_code == 404 and run.status_code == 404


async def test_compare_endpoint_deltas(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    async with client_for(app, world.editor) as http:
        created = await http.post(
            f"/api/v1/scans/{scan[0].id}/scenarios",
            json={"name": "No api", "spec": {"toggles": {"aws_instance.api": False}}},
        )
        other = created.json()["id"]
        response = await http.get(f"/api/v1/scenarios/{scan[1].id}/compare", params={"with": other})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["other_scenario_id"] == other
    assert body["state_changes"]["aws_instance.api"][1] == "excluded"
    assert set(body["total"]) == {"key", "base_usd", "other_usd", "delta_usd"}
    assert body["base_unpriced"] >= 1 and body["other_unpriced"] == 0


async def test_export_csv_columns(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    url = f"/api/v1/scenarios/{scan[1].id}/export"
    async with client_for(app, world.viewer) as http:
        response = await http.get(url, params={"format": "csv"})
        as_json = await http.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(response.text)))
    assert tuple(rows[0]) == CSV_COLUMNS
    assert rows[0] == [
        "address",
        "type",
        "component",
        "category",
        "quantity",
        "unit",
        "unit_price_usd",
        "monthly_usd",
        "state",
        "reason",
        "sku",
        "why_unpriced",
    ]
    api_rows = [r for r in rows[1:] if r[0] == "aws_instance.api"]
    assert api_rows and api_rows[0][1] == "aws_instance"
    # No prices are loaded in these tests, so the instance hours say why they are unknown.
    hours = [r for r in api_rows if r[2] == "instance_hours"]
    assert hours[0][-1] == "AWS prices have not been downloaded yet."
    assert as_json.json()["scenario"]["id"] == str(scan[1].id)
    assert "estimate" in as_json.json()["evaluation"]


async def test_scan_without_stack_cannot_be_evaluated(app: FastAPI, world: ProjectWorld) -> None:
    from stackweight_server.db.models.enums import ScanSource
    from stackweight_server.repositories.scans import ScanRepository

    async with services(app).sessionmaker() as db:
        empty = await ScanRepository(db).add(world.project.id, ScanSource.UPLOAD)  # type: ignore[union-attr]
        await db.commit()
    async with client_for(app, world.editor) as http:
        inline = await http.post(f"/api/v1/scans/{empty.id}/evaluate", json={})
        graph = await http.get(f"/api/v1/scans/{empty.id}/graph")
        scenario = await http.post(f"/api/v1/scans/{empty.id}/scenarios", json={"name": "x"})
    assert inline.status_code == 409 and graph.status_code == 409
    assert scenario.status_code == 409


async def test_unsaved_sweep_is_kept_and_answered_without_computing(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    engine = services(app).evaluator
    assert isinstance(engine, SweepingEvaluator)
    url = f"/api/v1/scans/{scan[0].id}/evaluate"
    body = {"toggles": {"aws_instance.api": False}}
    async with client_for(app, world.viewer) as http:
        first = (await http.post(url, params={"sweep": "true"}, json=body)).json()
        again = (await http.post(url, params={"sweep": "true"}, json=body)).json()
        plain = (await http.post(url, json=body)).json()
        other = (await http.post(url, params={"sweep": "true"}, json={})).json()
    assert first["cached"] is False and first["sweep_status"] == "ready"
    assert again["cached"] is True and again["duration_ms"] == 0
    assert again["sweep"] == first["sweep"] and again["input_hash"] == first["input_hash"]
    assert again["estimate"] == first["estimate"]
    assert plain["cached"] is True and plain["sweep_status"] == "not_requested"
    assert other["cached"] is False
    assert engine.calls == [True, True]


async def test_kept_result_without_sweep_does_not_answer_a_sweep(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    engine = services(app).evaluator
    assert isinstance(engine, SweepingEvaluator)
    url = f"/api/v1/scans/{scan[0].id}/evaluate"
    body = {"toggles": {"aws_instance.api": False}}
    async with client_for(app, world.viewer) as http:
        plain = (await http.post(url, json=body)).json()
        swept = (await http.post(url, params={"sweep": "true"}, json=body)).json()
        again = (await http.post(url, params={"sweep": "true"}, json=body)).json()
    assert plain["cached"] is False and swept["cached"] is False
    assert swept["sweep"] is not None and again["cached"] is True
    assert engine.calls == [False, True]
