"""Azure services that scale, written in every format we read, give the same units and bounds."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from support.estimating import MemoryPrices
from support.scaling_cases import links_of

from stackweight.timeline.infra import Group, read_group

TERRAFORM = """
resource "azurerm_eventhub_namespace" "bus" {
  name                     = "bus"
  sku                      = "Standard"
  capacity                 = 2
  auto_inflate_enabled     = true
  maximum_throughput_units = 12
}
resource "azurerm_application_gateway" "edge" {
  name = "edge"
  sku {
    name = "Standard_v2"
    tier = "Standard_v2"
  }
  autoscale_configuration {
    min_capacity = 2
    max_capacity = 9
  }
}
resource "azurerm_service_plan" "plan" {
  name                         = "plan"
  os_type                      = "Linux"
  sku_name                     = "EP2"
  worker_count                 = 1
  maximum_elastic_worker_count = 15
}
resource "azurerm_linux_function_app" "api" {
  name            = "api"
  service_plan_id = azurerm_service_plan.plan.id
  site_config {
    elastic_instance_minimum  = 2
    pre_warmed_instance_count = 3
    app_scale_limit           = 8
  }
}
resource "azurerm_mssql_server" "sql" { name = "sql" }
resource "azurerm_mssql_database" "shop" {
  name                        = "shop"
  server_id                   = azurerm_mssql_server.sql.id
  sku_name                    = "GP_S_Gen5_4"
  min_capacity                = 0.75
  auto_pause_delay_in_minutes = 90
}
"""
BICEP = """
param location string = 'westeurope'
resource bus 'Microsoft.EventHub/namespaces@2024-01-01' = {
  name: 'bus'
  location: location
  sku: { name: 'Standard', tier: 'Standard', capacity: 2 }
  properties: { isAutoInflateEnabled: true, maximumThroughputUnits: 12 }
}
resource edge 'Microsoft.Network/applicationGateways@2024-05-01' = {
  name: 'edge'
  location: location
  properties: {
    sku: { name: 'Standard_v2', tier: 'Standard_v2' }
    autoscaleConfiguration: { minCapacity: 2, maxCapacity: 9 }
  }
}
resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: 'plan'
  location: location
  kind: 'elastic'
  sku: { name: 'EP2', tier: 'ElasticPremium', capacity: 1 }
  properties: { reserved: true, maximumElasticWorkerCount: 15 }
}
resource api 'Microsoft.Web/sites@2024-04-01' = {
  name: 'api'
  location: location
  kind: 'functionapp,linux'
  properties: {
    serverFarmId: plan.id
    siteConfig: {
      minimumElasticInstanceCount: 2
      preWarmedInstanceCount: 3
      functionAppScaleLimit: 8
    }
  }
}
resource sql 'Microsoft.Sql/servers@2023-08-01' = {
  name: 'sql'
  location: location
}
resource shop 'Microsoft.Sql/servers/databases@2023-08-01' = {
  parent: sql
  name: 'shop'
  location: location
  sku: { name: 'GP_S_Gen5', tier: 'GeneralPurpose', family: 'Gen5', capacity: 4 }
  properties: { minCapacity: json('0.75'), autoPauseDelay: 90 }
}
"""
ARM = """
{
  "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#",
  "contentVersion": "1.0.0.0",
  "resources": [
    {"type": "Microsoft.EventHub/namespaces", "apiVersion": "2024-01-01", "name": "bus",
     "location": "westeurope", "sku": {"name": "Standard", "capacity": 2},
     "properties": {"isAutoInflateEnabled": true, "maximumThroughputUnits": 12}},
    {"type": "Microsoft.Network/applicationGateways", "apiVersion": "2024-05-01", "name": "edge",
     "location": "westeurope", "properties": {
       "sku": {"name": "Standard_v2", "tier": "Standard_v2"},
       "autoscaleConfiguration": {"minCapacity": 2, "maxCapacity": 9}}},
    {"type": "Microsoft.Web/serverfarms", "apiVersion": "2024-04-01", "name": "plan",
     "location": "westeurope", "kind": "elastic", "sku": {"name": "EP2", "capacity": 1},
     "properties": {"reserved": true, "maximumElasticWorkerCount": 15}},
    {"type": "Microsoft.Web/sites", "apiVersion": "2024-04-01", "name": "api",
     "location": "westeurope", "kind": "functionapp,linux", "properties": {
       "serverFarmId": "[resourceId('Microsoft.Web/serverfarms', 'plan')]",
       "siteConfig": {"minimumElasticInstanceCount": 2, "preWarmedInstanceCount": 3,
                      "functionAppScaleLimit": 8}}},
    {"type": "Microsoft.Sql/servers", "apiVersion": "2023-08-01", "name": "sql",
     "location": "westeurope"},
    {"type": "Microsoft.Sql/servers/databases", "apiVersion": "2023-08-01", "name": "sql/shop",
     "location": "westeurope", "sku": {"name": "GP_S_Gen5", "family": "Gen5", "capacity": 4},
     "properties": {"minCapacity": 0.75, "autoPauseDelay": 90}}
  ]
}
"""
KINDS = (
    "azurerm_eventhub_namespace",
    "azurerm_application_gateway",
    "azurerm_linux_function_app",
    "azurerm_mssql_database",
)


def groups(folder: Path, name: str, text: str) -> dict[str, Group]:
    links = links_of(folder, {name: text})
    return {k: read_group(links.typed(k)[0], links, MemoryPrices()) for k in KINDS}


@pytest.mark.parametrize(("name", "text"), [("arm", ARM), ("bicep", BICEP)])
def test_the_same_services_scale_alike(tmp_path: Path, name: str, text: str) -> None:
    written = groups(tmp_path / "tf", "terraform", TERRAFORM)
    other = groups(tmp_path / name, name, text)
    for kind in KINDS:
        one, two = written[kind], other[kind]
        assert (one.instances, one.elastic, one.vcpus) == (two.instances, two.elastic, two.vcpus)
        rules = [replace(g.scaling, source=None) if g.scaling else None for g in (one, two)]
        assert rules[0] == rules[1]
    bus = written["azurerm_eventhub_namespace"].scaling
    edge = written["azurerm_application_gateway"].scaling
    assert bus is not None
    assert edge is not None
    assert (bus.min, bus.max, edge.min, edge.max) == (2, 12, 2, 9)
    api = written["azurerm_linux_function_app"].elastic
    assert api is not None
    assert (api.low, api.high, api.spare) == (2, 8, 3)
    shop = written["azurerm_mssql_database"].elastic
    assert shop is not None
    assert (shop.low, shop.high, shop.pauses_after) == (0.75, 4, 5400)
