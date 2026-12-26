"""Azure services bought in units: Event Hubs, Service Bus, gateways and API Management.

Event Hubs and Application Gateway scale by a setting of their own; the others by an autoscale
setting of Azure Monitor that names them.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import replace
from typing import Final

from stackweight.timeline.facts import value_of
from stackweight.timeline.links import Links, at, number, text
from stackweight.timeline.readers.azure import autoscale_setting
from stackweight.timeline.readers.units import Reader, Units
from stackweight.timeline.scaling import NEVER, Scaling, Unread

__all__ = ["AZURE_UNITS", "COSMOS_PARENTS", "cosmos_scaling", "shared_units"]

COSMOS_PARENTS: Final[Mapping[str, str]] = {
    "azurerm_cosmosdb_sql_container": "azurerm_cosmosdb_sql_database",
    "azurerm_cosmosdb_mongo_collection": "azurerm_cosmosdb_mongo_database",
    "azurerm_cosmosdb_cassandra_table": "azurerm_cosmosdb_cassandra_keyspace",
    "azurerm_cosmosdb_gremlin_graph": "azurerm_cosmosdb_gremlin_database",
}
"""What holds the containers of Cosmos DB, by the type of the container."""

_WAF: Final = (
    "a web application firewall also scales by its compute units, and how many requests one takes "
    "depends on the rules; the load only shows its traffic"
)


def cosmos_scaling(address: str, most: float) -> Scaling:
    """Return the autoscale of a Cosmos DB container: all of ``most`` is there at any moment."""
    fact = "cosmos.autoscale_least"
    return Scaling(
        name="Cosmos DB autoscale",
        min=most * value_of(fact),
        max=most,
        target=100.0,
        facts=(fact,),
        source=address,
        peak_hour=True,
        at_once=True,
    )


def _event_hubs(address: str, links: Links) -> Units | None:
    """Throughput units: auto-inflate adds them and never takes one away."""
    attrs = links.attrs(address)
    count = number(attrs.get("capacity")) or 1.0
    if (text(attrs.get("sku")) or "Standard") == "Premium":
        return Units(count)
    high = number(attrs.get("maximum_throughput_units"))
    scaling = None
    if attrs.get("auto_inflate_enabled") is True and high is not None and high > count:
        scaling = Scaling(
            name="Event Hubs auto-inflate",
            min=count,
            max=high,
            metric="use",
            target=value_of("eventhubs.inflate_at"),
            period=60.0,
            points_in=NEVER,
            in_select="off",
            peak_hour=True,
            facts=("eventhubs.inflate_at", "eventhubs.inflate_s"),
            source=address,
        )
    return Units(count, scaling, value_of("eventhubs.inflate_s"))


def _gateway(address: str, links: Links) -> Units | None:
    """Instances of an Application Gateway v2; those of v1 stay as many as the code says."""
    attrs = links.attrs(address)
    tier = text(at(attrs, "sku", "tier")) or ""
    if not tier.endswith("_v2"):
        return None
    fixed = number(at(attrs, "sku", "capacity"))
    low = number(at(attrs, "autoscale_configuration", "min_capacity"))
    each = {"network_bps": (value_of("appgateway.instance_bytes"), "appgateway.instance_bytes")}
    if low is None:
        return Units(fixed or 1.0, each=each) if fixed else None
    high = number(at(attrs, "autoscale_configuration", "max_capacity"))
    most = high if high is not None else value_of("appgateway.max_instances")
    count = max(low, 1.0)  # with none reserved the gateway still answers
    facts = ["appgateway.scale_s", "appgateway.drain_s", "appgateway.scale_at"]
    if high is None:
        facts.append("appgateway.max_instances")
    scaling = Scaling(
        name="Application Gateway autoscaling",
        min=count,
        max=max(most, count),
        metric="use",
        target=value_of("appgateway.scale_at"),
        period=60.0,
        window_in=value_of("appgateway.drain_s"),
        facts=tuple(facts),
        source=address,
        unread=(Unread("autoscaling on firewall work", _WAF, address),) if "WAF" in tier else (),
    )
    return Units(count, scaling, value_of("appgateway.scale_s"), each)


def shared_units(address: str, links: Links) -> str | None:
    """Return the Cosmos DB database whose request units a container draws on, or None.

    "The throughput is shared across all the containers (called shared database containers) in the
    database", but for those that have their own: https://learn.microsoft.com/azure/cosmos-db/set-throughput
    """
    parent = COSMOS_PARENTS.get(links.graph.resources[address].type)
    if parent is None or _has_units(links.attrs(address)):
        return None
    return next((d for d in links.used_by(address, parent) if _has_units(links.attrs(d))), None)


def _has_units(attrs: Mapping[str, object]) -> bool:
    given = at(attrs, "autoscale_settings", "max_throughput")
    return number(given if given is not None else attrs.get("throughput")) is not None


def _by_setting(address: str, links: Links, count: float, high: float) -> Scaling | None:
    found = autoscale_setting(address, links)
    if found is None:
        return None
    most = min(found.max, high)
    return replace(found, min=min(found.min, most), max=max(most, min(count, high)))


def _service_bus(address: str, links: Links) -> Units | None:
    attrs = links.attrs(address)
    if text(attrs.get("sku")) != "Premium":
        return None
    count = number(attrs.get("capacity")) or 1.0
    found = _by_setting(address, links, count, 16.0)
    ready = value_of("servicebus.scale_s")
    scaling = replace(found, peak_hour=True) if found is not None else None
    return Units(count, scaling, ready, facts=("servicebus.scale_s",) if scaling else ())


def _api_management(address: str, links: Links) -> Units | None:
    name, _, units = (text(links.attrs(address).get("sku_name")) or "").partition("_")
    count = number(units)
    if name in ("", "Consumption", "Developer") or not count:
        return None
    ready = value_of("apim.scale_s")
    scaling = _by_setting(address, links, count, math.inf)
    if scaling is not None:  # it is locked until the unit that comes is there
        also = tuple(replace(rule, one_at_a_time=True) for rule in scaling.also)
        scaling = replace(scaling, one_at_a_time=True, also=also)
    return Units(count, scaling, ready, facts=("apim.scale_s",))


def _real_time(address: str, links: Links) -> Units | None:
    """Units of SignalR or Web PubSub, each for so many clients that stay connected."""
    attrs = links.attrs(address)
    sku = attrs.get("sku")
    name = text(sku) or text(at(sku, "name")) or ""
    count = number(attrs.get("capacity")) or number(at(sku, "capacity")) or 1.0
    fact = "signalr.connections_free" if name.startswith("Free") else "signalr.connections"
    each = {"connections": (value_of(fact), fact)}
    if not name.startswith("Premium"):
        return Units(count, each=each)  # autoscale is a feature of the Premium tier
    found = _by_setting(address, links, count, 1000.0)
    ready = value_of("signalr.scale_s")
    if found is not None and found.max > _SINGLE_UNITS:
        why = "from 10 units on there are only whole tens, and from 100 whole hundreds"
        found = replace(
            found, unread=(*found.unread, Unread("the size of a step above 10 units", why, address))
        )
    return Units(count, found, ready, each, facts=("signalr.scale_s",) if found else ())


_SINGLE_UNITS: Final = 10
"""Up to here SignalR may have any number of units."""

AZURE_UNITS: Final[Mapping[str, Reader]] = {
    "azurerm_eventhub_namespace": _event_hubs,
    "azurerm_application_gateway": _gateway,
    "azurerm_servicebus_namespace": _service_bus,
    "azurerm_api_management": _api_management,
    "azurerm_signalr_service": _real_time,
    "azurerm_web_pubsub": _real_time,
}
"""The reader of each type of Azure that is bought in units."""
