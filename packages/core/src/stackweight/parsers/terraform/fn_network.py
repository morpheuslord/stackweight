"""IP network functions: cidrhost, cidrnetmask, cidrsubnet, cidrsubnets (``ipaddress``)."""

from __future__ import annotations

import ipaddress

from stackweight.parsers.terraform.fnbase import HclFunction, arity, fn
from stackweight.parsers.terraform.hclvalues import EvalError, HclValue, to_number, to_string

type Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def _network(name: str, value: HclValue) -> Network:
    try:
        return ipaddress.ip_network(to_string(value), strict=False)
    except ValueError as exc:
        raise EvalError(f"{name}: invalid CIDR prefix: {exc}") from exc


def _int(name: str, value: HclValue) -> int:
    number = to_number(value)
    if not isinstance(number, int):
        raise EvalError(f"{name}: {number} is not a whole number")
    return number


@fn("cidrhost")
def _cidrhost(*args: HclValue) -> HclValue:
    arity("cidrhost", args, 2)
    network, host = _network("cidrhost", args[0]), _int("cidrhost", args[1])
    size = network.num_addresses
    if host < 0:
        host += size
    if not 0 <= host < size:
        raise EvalError(f"cidrhost: host number {args[1]} is outside {network}")
    return str(network.network_address + host)


@fn("cidrnetmask")
def _cidrnetmask(*args: HclValue) -> HclValue:
    arity("cidrnetmask", args, 1)
    network = _network("cidrnetmask", args[0])
    if network.version != 4:
        raise EvalError("cidrnetmask: only IPv4 prefixes have a netmask")
    return str(network.netmask)


def _subnet(name: str, network: Network, newbits: int, netnum: int) -> Network:
    prefix = network.prefixlen + newbits
    if newbits < 0 or prefix > network.max_prefixlen:
        raise EvalError(f"{name}: cannot add {newbits} bits to {network}")
    if not 0 <= netnum < 2**newbits:
        raise EvalError(f"{name}: network number {netnum} does not fit in {newbits} bits")
    start = int(network.network_address) + (netnum << (network.max_prefixlen - prefix))
    return ipaddress.ip_network((start, prefix)) if network.version == 4 else _v6(start, prefix)


def _v6(start: int, prefix: int) -> Network:
    return ipaddress.IPv6Network((start, prefix))


@fn("cidrsubnet")
def _cidrsubnet(*args: HclValue) -> HclValue:
    arity("cidrsubnet", args, 3)
    network = _network("cidrsubnet", args[0])
    subnet = _subnet("cidrsubnet", network, _int("c", args[1]), _int("c", args[2]))
    return str(subnet)


@fn("cidrsubnets")
def _cidrsubnets(*args: HclValue) -> HclValue:
    """Allocate consecutive, aligned subnets, as Terraform's ``cidrsubnets`` does."""
    if not args:
        raise EvalError("cidrsubnets: needs a prefix")
    network = _network("cidrsubnets", args[0])
    base, bits = int(network.network_address), network.max_prefixlen
    end = base + network.num_addresses
    current, out = base, list[HclValue]()
    for value in args[1:]:
        newbits = _int("cidrsubnets", value)
        prefix = network.prefixlen + newbits
        if newbits < 1 or prefix > bits:
            raise EvalError(f"cidrsubnets: cannot add {newbits} bits to {network}")
        size = 1 << (bits - prefix)
        current = -(-current // size) * size
        if current + size > end:
            raise EvalError(f"cidrsubnets: not enough space in {network}")
        out.append(str(ipaddress.ip_network((current, prefix))))
        current += size
    return out


FUNCTIONS: list[HclFunction] = [_cidrhost, _cidrnetmask, _cidrsubnet, _cidrsubnets]
