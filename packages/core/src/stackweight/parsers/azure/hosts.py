"""Links that a template writes as a host name.

An application setting often names a server by its address (``orders.servicebus.windows.net``)
and not by its id. Azure builds that address from the resource's own name, so the name leads
back to the resource. The suffixes are the public zones that Azure documents:
https://learn.microsoft.com/en-us/azure/private-link/private-endpoint-dns
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Final

from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.models.values import JSONValue

__all__ = ["host_links"]

_APPS: Final = (
    *("azurerm_linux_web_app", "azurerm_windows_web_app", "azurerm_linux_function_app"),
    *("azurerm_windows_function_app", "azurerm_function_app_flex_consumption"),
    "azurerm_logic_app_standard",
)
_BUSES: Final = (
    *("azurerm_servicebus_namespace", "azurerm_eventhub_namespace", "azurerm_relay_namespace"),
)
_COSMOS: Final = ("azurerm_cosmosdb_account",)
_STORAGE: Final = ("azurerm_storage_account",)
_COGNITIVE: Final = ("azurerm_cognitive_account",)

_SUFFIXES: Final[Mapping[str, tuple[str, ...]]] = {
    "azconfig.io": ("azurerm_app_configuration",),
    "azure-api.net": ("azurerm_api_management",),
    "azurecr.io": ("azurerm_container_registry",),
    "azurewebsites.net": _APPS,
    "cassandra.cosmos.azure.com": _COSMOS,
    "cognitiveservices.azure.com": _COGNITIVE,
    "database.windows.net": ("azurerm_mssql_server",),
    "documents.azure.com": _COSMOS,
    "gremlin.cosmos.azure.com": _COSMOS,
    "mongo.cosmos.azure.com": _COSMOS,
    "mysql.database.azure.com": ("azurerm_mysql_flexible_server",),
    "openai.azure.com": _COGNITIVE,
    "postgres.database.azure.com": ("azurerm_postgresql_flexible_server",),
    "redis.cache.windows.net": ("azurerm_redis_cache",),
    "search.windows.net": ("azurerm_search_service",),
    "service.signalr.net": ("azurerm_signalr_service",),
    "servicebus.windows.net": _BUSES,
    "table.cosmos.azure.com": _COSMOS,
    "vault.azure.net": ("azurerm_key_vault",),
    "webpubsub.azure.com": ("azurerm_web_pubsub",),
    **{
        f"{part}.core.windows.net": _STORAGE
        for part in ("blob", "dfs", "file", "queue", "table", "web")
    },
}
_HOST: Final = re.compile(
    rf"(?<![\w{{}}-])([\w{{}}-]+)\.({'|'.join(map(re.escape, _SUFFIXES))})(?![\w.-])", re.IGNORECASE
)
_ACCOUNT: Final = re.compile(r"\bAccountName=([\w{}-]+)", re.IGNORECASE)
"""How a storage connection string names its account."""


def host_links(resources: Iterable[Resource], known: Iterable[Edge]) -> list[Edge]:
    """Return a link for every host name that is the address of a resource of the stack.

    A name that two resources share is left alone, and so is a pair that is linked already.
    """
    given = list(resources)
    linked = {(e.source, e.target) for e in known}
    names = _Names(given)
    out: list[Edge] = []
    for resource in given:
        for attribute, value in resource.attributes.items():
            if attribute == "name":  # a private DNS zone may be called like a server
                continue
            for target in {t for text in _texts(value.value) for t in names.within(text)}:
                if target != resource.address and (resource.address, target) not in linked:
                    linked.add((resource.address, target))
                    out.append(
                        Edge(
                            source=resource.address,
                            target=target,
                            kind=EdgeKind.REFERENCE,
                            attribute=attribute,
                        )
                    )
    return sorted(out, key=lambda e: (e.source, e.target))


class _Names:
    """The resources by type and name, without the names that are used twice."""

    def __init__(self, resources: Iterable[Resource]) -> None:
        types = {t for found in _SUFFIXES.values() for t in found}
        self.found: dict[tuple[str, str], str | None] = {}
        for resource in resources:
            name = resource.attributes.get("name")
            if resource.type not in types or name is None or not isinstance(name.value, str):
                continue
            key = (resource.type, name.value.lower())
            self.found[key] = None if key in self.found else resource.address

    def within(self, text: str) -> Iterator[str]:
        """Return the addresses of the resources whose hosts a text names."""
        for match in _HOST.finditer(text):
            yield from self._one(match[1], _SUFFIXES[match[2].lower()])
        for match in _ACCOUNT.finditer(text):
            yield from self._one(match[1], _STORAGE)

    def _one(self, name: str, types: tuple[str, ...]) -> Iterator[str]:
        found = {a for t in types if (a := self.found.get((t, name.lower()))) is not None}
        if len(found) == 1:
            yield from found


def _texts(value: JSONValue) -> Iterator[str]:
    if isinstance(value, str):
        if "." in value or "=" in value:
            yield value
    elif isinstance(value, list):
        for member in value:
            yield from _texts(member)
    elif isinstance(value, dict):
        for member in value.values():
            yield from _texts(member)
