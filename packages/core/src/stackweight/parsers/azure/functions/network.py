"""Functions on address ranges."""

from __future__ import annotations

import ipaddress
from typing import Any, Final

from stackweight.parsers.azure.blanks import EvalError
from stackweight.parsers.azure.evaluator import Evaluator
from stackweight.parsers.azure.functions.base import Registry, number, string

FUNCTIONS: Final = Registry()

type _Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def _network(name: str, value: Any) -> _Network:  # noqa: ANN401
    try:
        return ipaddress.ip_network(string(name, value), strict=False)
    except ValueError:
        raise EvalError(f"{name} cannot read {value[:64]!r} as an address range") from None


@FUNCTIONS.add("parseCidr", 1)
def _parse_cidr(_ev: Evaluator, args: list[Any]) -> dict[str, Any]:
    network = _network("parseCidr", args[0])
    first, last = int(network.network_address), int(network.broadcast_address)
    out: dict[str, Any] = {
        "network": str(network.network_address),
        "netmask": str(network.netmask),
    }
    family = type(network.network_address)
    if network.version == 4:
        out["broadcast"] = str(network.broadcast_address)
        if network.num_addresses > 2:
            first, last = first + 1, last - 1
    return {
        **out,
        "firstUsable": str(family(first)),
        "lastUsable": str(family(last)),
        "cidr": network.prefixlen,
    }


@FUNCTIONS.add("cidrSubnet", 3)
def _cidr_subnet(_ev: Evaluator, args: list[Any]) -> str:
    network = _network("cidrSubnet", args[0])
    size, index = number("cidrSubnet", args[1]), number("cidrSubnet", args[2])
    extra = size - network.prefixlen
    if not 0 <= extra <= network.max_prefixlen or size > network.max_prefixlen:
        raise EvalError(f"/{size} does not fit in {network}")
    if not 0 <= index < 2**extra:
        raise EvalError(f"{network} has no /{size} subnet number {index}")
    start = int(network.network_address) + index * 2 ** (network.max_prefixlen - size)
    return f"{type(network.network_address)(start)}/{size}"


@FUNCTIONS.add("cidrHost", 2)
def _cidr_host(_ev: Evaluator, args: list[Any]) -> str:
    """Number 0 is the address after the network's own; IPv4 also keeps the last one."""
    network, index = _network("cidrHost", args[0]), number("cidrHost", args[1])
    if not 0 <= index < network.num_addresses - (2 if network.version == 4 else 1):
        raise EvalError(f"{network} has no host number {index}")
    return str(network.network_address + index + 1)
