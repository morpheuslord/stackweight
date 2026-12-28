"""Find how each resource's traffic leaves its network, from the code of the network.

A server in a private subnet reaches a service that is outside every network (a bucket, a queue,
a table) the way its route table gives: through a NAT gateway, which charges per GB, or past it
through an endpoint. A gateway endpoint of AWS and a service endpoint of Azure are free, an
interface endpoint and a private endpoint have a price of their own.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Final

from pydantic import BaseModel, ConfigDict

from stackweight.graph.gateways import SUBNETS, References, is_network, subnets_of
from stackweight.models.graph import Edge
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue

__all__ = ["ANY_SERVICE", "WayOut", "outside_service", "ways_out"]

ANY_SERVICE: Final = "*"
"""Stands for every service in :attr:`WayOut.notes`."""

_AWS_SERVICES: Final = {
    "aws_s3_bucket": "s3",
    "aws_dynamodb_table": "dynamodb",
    "aws_sqs_queue": "sqs",
    "aws_sns_topic": "sns",
    "aws_kinesis_stream": "kinesis-streams",
    "aws_kinesis_firehose_delivery_stream": "kinesis-firehose",
    "aws_cloudwatch_log_group": "logs",
    "aws_cloudwatch_event_bus": "events",
    "aws_lambda_function": "lambda",
    "aws_sfn_state_machine": "states",
    "aws_secretsmanager_secret": "secretsmanager",  # nosec B105  # a service, not a password
    "aws_ssm_parameter": "ssm",
    "aws_kms_key": "kms",
    "aws_ecr_repository": "ecr.dkr",
    "aws_api_gateway_rest_api": "execute-api",
    "aws_apigatewayv2_api": "execute-api",
    "aws_athena_workgroup": "athena",
    "aws_cognito_user_pool": "cognito-idp",
}
"""Services without a place in a network, by the last part of their endpoint's name."""
_AZURE_SERVICES: Final = {
    "azurerm_storage_": "Microsoft.Storage",
    "azurerm_cosmosdb_": "Microsoft.AzureCosmosDB",
    "azurerm_servicebus_": "Microsoft.ServiceBus",
    "azurerm_eventhub": "Microsoft.EventHub",
    "azurerm_mssql_server": "Microsoft.Sql",
    "azurerm_mssql_database": "Microsoft.Sql",
    "azurerm_mssql_elasticpool": "Microsoft.Sql",
    "azurerm_key_vault": "Microsoft.KeyVault",
    "azurerm_container_registry": "Microsoft.ContainerRegistry",
    "azurerm_cognitive_": "Microsoft.CognitiveServices",
    "azurerm_log_analytics_workspace": "log analytics",
    "azurerm_search_service": "search",
}
"""The same for Azure, by the start of the type; a service endpoint has the name given here."""

_ENDPOINT: Final = re.compile(
    r"(?:com\.amazonaws|cn\.com\.amazonaws|aws\.api)\.(?:\$\{[^}]*\}|[a-z0-9-]+)\.([a-z0-9.-]+)"
)
_PLACES: Final = (
    "subnet_id",
    "subnet_ids",
    "vpc_zone_identifier",
    "subnets",
    "vnet_subnet_id",
    "virtual_network_subnet_id",
)
"""Settings that put a resource in a subnet."""
_PUBLIC: Final = ("associate_public_ip_address", "assign_public_ip", "public_ip_address_id")
_JOINS: Final = (
    "aws_vpc_peering_connection",
    "aws_ec2_transit_gateway_vpc_attachment",
    "aws_vpn_connection",
    "azurerm_virtual_network_peering",
    "azurerm_virtual_hub_connection",
    "azurerm_virtual_network_gateway_connection",
)


class WayOut(BaseModel):
    """How what one resource sends leaves its network.

    Attributes:
        gateways: The NAT gateways its subnets' routes lead to.
        in_zone: Whether each of its subnets has its gateway in its own zone.
        past: What takes another way than the gateway: endpoints with a price by service, or by
            the address of the resource they lead to. An empty list is a way that is free.
        notes: What the code leaves open about an endpoint, by service.
        unclear: Why the way out cannot be read from the code; ``None`` when it can.
        joined: Whether another network is joined to this one, so that not all that goes to
            another region goes through the gateway.
    """

    model_config = ConfigDict(extra="forbid")

    gateways: list[str] = []
    in_zone: bool = False
    past: dict[str, list[str]] = {}
    notes: dict[str, str] = {}
    unclear: str | None = None
    joined: bool = False


def outside_service(type_: str) -> str | None:
    """Return the service a type belongs to when it is in no network, else ``None``."""
    if type_ in _AWS_SERVICES:
        return _AWS_SERVICES[type_]
    return next((s for start, s in _AZURE_SERVICES.items() if type_.startswith(start)), None)


def _value(resource: Resource, name: str) -> JSONValue:
    found = resource.attributes.get(name)
    return None if found is None else found.value


def _holds(value: JSONValue, names: tuple[str, ...]) -> bool:
    """Whether a setting of one of the names is on, at any depth."""
    if isinstance(value, dict):
        return any(bool(v) if k in names else _holds(v, names) for k, v in value.items())
    return isinstance(value, list) and any(_holds(v, names) for v in value)


def _is_public(resource: Resource) -> bool:
    return any(
        bool(v.value) if k in _PUBLIC else _holds(v.value, _PUBLIC)
        for k, v in resource.attributes.items()
    )


def _is_given(value: AttrValue | None) -> bool:
    return value is not None and (value.is_unknown or bool(value.value))


def _names(value: JSONValue) -> Iterator[str]:
    """Yield the names of all settings in a value, at any depth."""
    if isinstance(value, dict):
        for key, held in value.items():
            yield key
            yield from _names(held)
    elif isinstance(value, list):
        for held in value:
            yield from _names(held)


def _is_placed(resource: Resource) -> bool:
    """Whether a resource says that it is in a subnet."""
    return any(
        _is_given(value) and (name in _PLACES or any(n in _PLACES for n in _names(value.value)))
        for name, value in resource.attributes.items()
    )


class _Aws:
    """The networks of AWS in the code: tables, routes and endpoints."""

    def __init__(self, refs: References) -> None:
        self.refs = refs
        self.endpoints = [a for a, r in refs.resources.items() if r.type == "aws_vpc_endpoint"]
        self.tables: dict[str, list[str]] = {}

    def tables_of(self, subnet: str) -> list[str]:
        """Return the route table of a subnet; the main one of its network without one."""
        if subnet in self.tables:
            return self.tables[subnet]
        refs = self.refs
        links = refs.by(subnet, "aws_route_table_association")
        found = [t for link in links for t in refs.to(link, "aws_route_table")]
        if not found and not links:
            for vpc in refs.to(subnet, "aws_vpc"):
                found += refs.by(vpc, "aws_default_route_table")
                for main in refs.by(vpc, "aws_main_route_table_association"):
                    found += refs.to(main, "aws_route_table")
        self.tables[subnet] = list(dict.fromkeys(found))
        return self.tables[subnet]

    def leads_to(self, subnet: str, *types: str) -> list[str]:
        """Return what the routes of a subnet lead to, of the given types."""
        found: list[str] = []
        for table in self.tables_of(subnet):
            for holder in (table, *self.refs.by(table, "aws_route")):
                found += self.refs.to(holder, *types)
        return found

    def past(self, subnets: list[str], way: WayOut) -> None:
        """Find the endpoints that take traffic past the gateway, and what is open about them."""
        for address in self.endpoints:
            endpoint = self.refs.resources[address]
            kind = _value(endpoint, "vpc_endpoint_type") or "Gateway"
            if kind not in ("Gateway", "Interface") or not self._same_network(address, subnets):
                continue
            name = _value(endpoint, "service_name")
            match = _ENDPOINT.fullmatch(name) if isinstance(name, str) else None
            if match is None:
                way.notes[ANY_SERVICE] = f"what {address} leads to cannot be read from the code"
                continue
            service = match[1]
            if kind == "Gateway":
                self._gateway_endpoint(address, service, subnets, way)
            elif service not in way.past:
                self._interface_endpoint(address, service, way)

    def _gateway_endpoint(
        self, address: str, service: str, subnets: list[str], way: WayOut
    ) -> None:
        refs = self.refs
        served = set(refs.to(address, "aws_route_table", "aws_default_route_table"))
        for link in refs.by(address, "aws_vpc_endpoint_route_table_association"):
            served.update(refs.to(link, "aws_route_table", "aws_default_route_table"))
        tables = [self.tables_of(s) for s in subnets]
        if all(t and served.issuperset(t) for t in tables):
            way.past[service] = []
            way.notes.pop(service, None)
        elif not served and _is_given(refs.resources[address].attributes.get("route_table_ids")):
            way.notes[service] = f"the route tables of {address} are not in the code"
        elif any(served.intersection(t) for t in tables):
            way.notes[service] = f"{address} is in the route tables of some of its subnets only"

    def _interface_endpoint(self, address: str, service: str, way: WayOut) -> None:
        endpoint = self.refs.resources[address]
        if _value(endpoint, "private_dns_enabled") is True or not way.gateways:
            way.past[service] = [address]
            way.notes.pop(service, None)
        else:
            way.notes[service] = (
                f"{address} does not say that private DNS is on, without which a program has to "
                "ask for it by name"
            )

    def _same_network(self, endpoint: str, subnets: list[str]) -> bool:
        mine = set(self.refs.to(endpoint, "aws_vpc"))
        theirs = {v for s in subnets for v in self.refs.to(s, "aws_vpc")}
        return not mine or not theirs or bool(mine & theirs)

    def unclear(self, subnets: list[str]) -> str | None:
        """Say why the way out of the subnets is not known, when neither gateway is found."""
        for subnet in subnets:
            if _value(self.refs.resources[subnet], "map_public_ip_on_launch") is True:
                continue
            if not self.tables_of(subnet):
                return f"no route table of {subnet} is in the code"
            if not self.leads_to(subnet, "aws_internet_gateway", "aws_nat_gateway"):
                return f"the route table of {subnet} has no way out that can be read"
        return None


def _azure_past(refs: References, subnets: list[str], way: WayOut) -> None:
    allowed: list[set[str]] = []
    for subnet in subnets:
        named = _value(refs.resources[subnet], "service_endpoints")
        allowed.append(
            {n for n in named if isinstance(n, str)} if isinstance(named, list) else set()
        )
    for service in set.intersection(*allowed) if allowed else set():
        way.past[service.removesuffix(".Global")] = []


def _private_endpoints(refs: References) -> dict[str, list[str]]:
    """Return the private endpoints of Azure by the address of what they lead to."""
    out: dict[str, list[str]] = {}
    for address, resource in refs.resources.items():
        if resource.type != "azurerm_private_endpoint":
            continue
        reached = [t for t in refs.out.get(address, ()) if outside_service(refs.resources[t].type)]
        for target in reached:  # and what is in the account it leads to
            kin = [
                t
                for t in refs.back.get(target, ())
                if t in refs.resources
                and outside_service(refs.resources[t].type)
                == outside_service(refs.resources[target].type)
            ]
            for one in (target, *kin):
                out.setdefault(one, []).append(address)
    return out


def _in_own_zone(refs: References, subnets: list[str], gateways: Mapping[str, list[str]]) -> bool:
    def zone(address: str) -> JSONValue:
        return refs.resources[address].placement.zone.value or _value(
            refs.resources[address], "availability_zone"
        )

    return all(
        gateways[s]
        and zone(s) is not None
        and all(
            zone(g) == zone(s) or any(zone(p) == zone(s) for p in refs.to(g, *SUBNETS))
            for g in gateways[s]
        )
        for s in subnets
    )


def ways_out(
    resources: Mapping[str, Resource],
    edges: Iterable[Edge],
    gateways: Mapping[str, list[str]],
    of_subnet: Mapping[str, list[str]],
) -> dict[str, WayOut]:
    """Return the way out of each resource that is in a subnet of AWS or Azure.

    Args:
        resources: The graph's resources by address.
        edges: Its edges; only references are read.
        gateways: The NAT gateways by resource, from
            :func:`~stackweight.graph.gateways.internet_gateways`.
        of_subnet: The NAT gateways by subnet, from the same place.
    """
    refs = References(resources, edges)
    aws = _Aws(refs)
    private = _private_endpoints(refs)
    joined = any(r.type in _JOINS for r in resources.values())
    out: dict[str, WayOut] = {}
    for address, resource in resources.items():
        if (
            resource.provider not in ("aws", "azure")
            or resource.derived_from is not None
            or resource.type in SUBNETS
            or is_network(resource.type)
        ):
            continue
        subnets = subnets_of(refs, address)
        if not subnets:
            nics = [resources[n] for n in refs.to(address, "azurerm_network_interface")]
            if any(_is_placed(r) for r in (resource, *nics)):
                public = any(_is_public(r) for r in (resource, *nics))
                reason = None if public else "its subnet is not in the code"
                out[address] = WayOut(unclear=reason, joined=joined)
            continue
        way = WayOut(gateways=gateways.get(address, []), joined=joined)
        if resource.provider == "aws":
            if not way.gateways:  # the main table of the network, which no association names
                led = [g for s in subnets for g in aws.leads_to(s, "aws_nat_gateway")]
                way.gateways = list(dict.fromkeys(led))
            aws.past(subnets, way)
            if not way.gateways and not _is_public(resource):
                way.unclear = aws.unclear(subnets)
        else:
            _azure_past(refs, subnets, way)
            way.past |= private
        way.in_zone = bool(way.gateways) and _in_own_zone(
            refs, subnets, {s: of_subnet.get(s, []) for s in subnets}
        )
        out[address] = way
    return out
