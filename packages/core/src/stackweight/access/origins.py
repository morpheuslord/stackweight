"""Tell what a rule's source is: everyone, Cloudflare, CloudFront, a private network or a list.

The Cloudflare ranges are the ones published at https://www.cloudflare.com/ips/ (read on
2026-12-24; the list last changed in 2021). A rule that uses ``data.cloudflare_ip_ranges``
or a list of ranges that all sit inside them lets in only Cloudflare.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from typing import Final

from stackweight.access.model import AccessOrigin, OriginKind
from stackweight.access.reader import GraphReader, blocks

__all__ = ["address_origins", "port_range", "prefix_list_origin"]

type _Network = ipaddress.IPv4Network | ipaddress.IPv6Network

_CLOUDFLARE: Final[tuple[_Network, ...]] = tuple(
    ipaddress.ip_network(n)
    for n in (
        *("173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22"),
        *("141.101.64.0/18", "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20"),
        *("197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13"),
        *("104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22"),
        *("2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32"),
        *("2405:8100::/32", "2a06:98c0::/29", "2c0f:f248::/32"),
    )
)
_ANYONE: Final = frozenset({"0.0.0.0/0", "::/0", "*", "internet", "any"})
_INSIDE: Final = frozenset({"virtualnetwork", "azureloadbalancer"})
_CLOUDFRONT_LIST: Final = "cloudfront.origin-facing"
_SHOWN: Final = 4


def port_range(low: object, high: object, protocol: object = None) -> str:
    """Return ports as shown: ``443``, ``8080-8090`` or ``all``."""
    if str(protocol) == "-1" or low is None:
        return "all"
    if high in (None, low):
        return "all" if low in (-1, "-1", "*") else str(low)
    if (str(low), str(high)) in {("0", "65535"), ("1", "65535"), ("0", "0")}:
        return "all"
    return f"{low}-{high}"


def _network(text: str) -> _Network | None:
    try:
        return ipaddress.ip_network(text, strict=False)
    except ValueError:
        return None


def _is_cloudflare(network: _Network) -> bool:
    return any(
        network.version == known.version and network.subnet_of(known)  # type: ignore[arg-type]
        for known in _CLOUDFLARE
    )


def address_origins(
    reader: GraphReader, values: Iterable[str], ports: str, via: str
) -> list[AccessOrigin]:
    """Return who a list of address ranges, service tags or references lets in."""
    out: dict[tuple[str, str | None], AccessOrigin] = {}
    plain: dict[OriginKind, list[str]] = {}
    for value in values:
        if "${" in value:
            origin = _referenced(reader, value, ports, via)
            out[origin.kind, origin.name] = origin
        else:
            plain.setdefault(_kind_of(value), []).append(value)
    for kind, names in plain.items():
        origin = AccessOrigin(kind=kind, name=_shown(kind, names), ports=ports, via=via)
        out[origin.kind, origin.name] = origin
    return list(out.values())


def _kind_of(value: str) -> OriginKind:
    lowered = value.lower()
    if lowered in _ANYONE:
        return "internet"
    if lowered in _INSIDE:
        return "network"
    network = _network(value)
    if network is None:
        return "service"
    if _is_cloudflare(network):
        return "cloudflare"
    return "network" if network.is_private else "addresses"


def _shown(kind: OriginKind, names: list[str]) -> str | None:
    if kind == "internet":
        return None
    if kind == "cloudflare":
        return "Cloudflare's addresses"
    more = len(names) - _SHOWN
    return ", ".join(names[:_SHOWN]) + (f" and {more} more" if more > 0 else "")


def _referenced(reader: GraphReader, text: str, ports: str, via: str) -> AccessOrigin:
    if "cloudflare_ip_ranges" in text:
        return AccessOrigin(kind="cloudflare", name="Cloudflare's addresses", ports=ports, via=via)
    named = reader.in_text(text)
    if named:
        kind = reader.graph.resources[named[0]].type
        if kind in {"aws_vpc", "aws_subnet", "google_compute_subnetwork", "azurerm_subnet"}:
            return AccessOrigin(kind="network", name=named[0], ports=ports, via=via)
        if kind in {"aws_eip", "aws_nat_gateway", "aws_instance", "azurerm_public_ip"}:
            return AccessOrigin(kind="addresses", name=named[0], ports=ports, via=via)
    return AccessOrigin(kind="unknown", name=f"{text} is not known", ports=ports, via=via)


def prefix_list_origin(reader: GraphReader, text: str, ports: str, via: str) -> AccessOrigin:
    """Return who an AWS prefix list lets in: CloudFront's own list, or a list of the stack."""
    for address in reader.in_text(text):
        resource = reader.graph.resources[address]
        name = reader.known(resource, "name")
        if isinstance(name, str) and _CLOUDFRONT_LIST in name:
            return AccessOrigin(
                kind="cloudfront", name="CloudFront's addresses", ports=ports, via=via
            )
        if resource.type == "aws_ec2_managed_prefix_list" and resource.mode == "managed":
            cidrs = [str(e["cidr"]) for e in blocks(reader.known(resource, "entry")) if "cidr" in e]
            if cidrs:
                return address_origins(reader, cidrs, ports, address)[0]
    return AccessOrigin(kind="unknown", name=f"prefix list {text}", ports=ports, via=via)
