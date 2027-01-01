"""No priced type may leave an estimate without a word."""

from __future__ import annotations

from typing import Final

import pytest
from support.estimating import AnyPrice, resource
from support.resources import stack_of

from stackweight.catalog import Catalog
from stackweight.catalog.schema import CostModel
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate
from stackweight.graph.build import build_graph

CATALOG: Final = Catalog.load_builtin()
REGIONS: Final = {"aws": "us-east-1", "azure": "westeurope", "gcp": "europe-west1"}

STILL_LEFT_OUT: Final = {
    ("azurerm_analysis_services_server", "replica_hours"): "query replicas, which no code names",
    ("azurerm_cosmosdb_account", "provisioned_throughput"): "priced on its databases",
    ("azurerm_healthbot", "extra_medical_units"): "above 1,000 a month",
    ("azurerm_healthbot", "extra_messages"): "above 10,000 a month",
    ("azurerm_mssql_database", "backup_storage"): "only what is beyond the size of the data",
    ("azurerm_security_center_subscription_pricing", "storage_transactions"): "above a limit",
    ("azurerm_security_center_subscription_pricing", "image_scans"): "above a limit",
    ("azurerm_signalr_service", "messages"): "above a million a day for each unit",
    ("azurerm_storage_account", "early_deletion"): "depends on what people delete",
    ("azurerm_virtual_network_gateway", "extra_point_to_site"): "above 128 connections",
    ("azurerm_web_pubsub", "messages"): "above a million a day for each unit",
    ("google_container_cluster", "pod_storage"): "above what each pod gets",
}
"""Charges the settings allow but do not cause; the page "What is missing" lists them too."""


def _alone(model: CostModel, catalog: Catalog = CATALOG) -> tuple[str, Estimate]:
    """Estimate one resource of a type with no setting and no usage figure."""
    address = f"{model.type}.x"
    item = resource(address, model.type, provider=model.provider, region=REGIONS[model.provider])
    graph = build_graph(stack_of([item], []), catalog)
    engine = EstimateEngine(catalog, AnyPrice())
    return address, engine.estimate(graph, {}, PricingAdjustments(), offers=False)


@pytest.mark.parametrize("provider", REGIONS)
def test_every_type_shows_a_line_or_says_why_it_costs_nothing(provider: str) -> None:
    silent = []
    for model in CATALOG.cost_models():
        if model.provider != provider:
            continue
        address, found = _alone(model)
        lines = [line for line in found.line_items if line.address == address]
        reason = found.resource_reasons.get(address, "")
        if not lines and (not reason or "none of its charges" in reason):
            silent.append(model.type)
    # Give such a type a rule for its figure, or say in `no_charge` why it is free.
    assert silent == []


@pytest.mark.parametrize("provider", REGIONS)
def test_every_type_that_asks_for_a_figure_has_a_rule_for_it(provider: str) -> None:
    asked = [
        line.reason
        for model in CATALOG.cost_models()
        if model.provider == provider
        for line in _alone(model)[1].line_items
        if line.reason is not None and "usage figure" in line.reason
        # Its rule reads the size of the disk, which every real database has.
        if model.type != "aws_db_instance"
    ]
    assert asked == []


def test_a_charge_that_a_setting_switches_on_is_not_left_out() -> None:
    left_out = {
        (model.type, charge.id)
        for model in CATALOG.cost_models()
        if model.provider in REGIONS
        for charge in model.components
        if charge.skip_without_usage and "attrs." in (charge.when or "")
        if set(charge.usage_keys) - {r.usage_key for r in CATALOG.usage_assumptions(model.type)}
    }
    assert left_out == STILL_LEFT_OUT.keys()
