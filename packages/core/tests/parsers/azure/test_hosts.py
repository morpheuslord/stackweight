"""Links that a setting writes as a host name."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.azure import arm, parse, write

APP = "azurerm_linux_web_app.app"


def resource(type_: str, name: str, **extra: object) -> dict[str, object]:
    return {
        "type": type_,
        "apiVersion": "2024-01-01",
        "name": name,
        "location": "westeurope",
        **extra,
    }


def linked(tmp_path: Path, setting: str, *others: dict[str, object]) -> list[tuple[str, str]]:
    app = resource(
        "Microsoft.Web/sites",
        "app",
        kind="app,linux",
        properties={"siteConfig": {"appSettings": [{"name": "A", "value": setting}]}},
    )
    stack = parse(write(tmp_path, {"t.json": arm([app, *others])}), "t.json")
    return [(e.source, e.target) for e in stack.edges]


@pytest.mark.parametrize(
    ("setting", "type_", "target"),
    [
        (
            "Server=tcp:mine.database.windows.net,1433;Database=x;",
            "Microsoft.Sql/servers",
            "azurerm_mssql_server.mine",
        ),
        ("MINE.redis.cache.windows.net:6380", "Microsoft.Cache/redis", "azurerm_redis_cache.mine"),
        (
            "Endpoint=sb://mine.servicebus.windows.net/;SharedAccessKeyName=x",
            "Microsoft.EventHub/namespaces",
            "azurerm_eventhub_namespace.mine",
        ),
        (
            "DefaultEndpointsProtocol=https;AccountName=mine;AccountKey=x",
            "Microsoft.Storage/storageAccounts",
            "azurerm_storage_account.mine",
        ),
        (
            "@Microsoft.KeyVault(SecretUri=https://mine.vault.azure.net/secrets/s/)",
            "Microsoft.KeyVault/vaults",
            "azurerm_key_vault.mine",
        ),
        (
            "https://mine.documents.azure.com:443/",
            "Microsoft.DocumentDB/databaseAccounts",
            "azurerm_cosmosdb_account.mine",
        ),
    ],
)
def test_the_host_of_a_resource_is_a_link(
    tmp_path: Path, setting: str, type_: str, target: str
) -> None:
    assert linked(tmp_path, setting, resource(type_, "mine")) == [(APP, target)]


def test_a_generated_name_is_matched_too(tmp_path: Path) -> None:
    name = "[concat('sql', uniqueString(resourceGroup().id))]"
    server = resource("Microsoft.Sql/servers", name)
    setting = (
        "[format('{0}.database.windows.net', concat('sql', uniqueString(resourceGroup().id)))]"
    )
    ((_, target),) = linked(tmp_path, setting, server)
    assert target.startswith("azurerm_mssql_server.sql")


def test_other_hosts_are_not_links(tmp_path: Path) -> None:
    server = resource("Microsoft.Sql/servers", "mine")
    for setting in (
        "theirs.database.windows.net",
        "mine.database.windows.net.example.com",
        "mine.example.com",
        "x-mine.database.windows.net",
    ):
        assert linked(tmp_path, setting, server) == []


def test_a_private_zone_is_not_a_link(tmp_path: Path) -> None:
    zone = resource("Microsoft.Network/privateDnsZones", "mine.postgres.database.azure.com")
    server = resource("Microsoft.DBforPostgreSQL/flexibleServers", "mine")
    assert linked(tmp_path, "x", zone, server) == []
