"""Find what stands in front of each resource: proxied DNS records, CDNs, balancers, tunnels."""

from __future__ import annotations

from typing import Final

from stackweight.access.reader import GraphReader

__all__ = ["fronts_of"]

_CLOUDFLARE_FRONTS: Final = (
    "cloudflare_load_balancer_pool",
    "cloudflare_zero_trust_tunnel_cloudflared_config",
)


def fronts_of(reader: GraphReader) -> dict[str, list[str]]:
    """Return, per resource, the addresses of the edge networks that send it traffic."""
    out: dict[str, list[str]] = {}
    for record in reader.of_type("cloudflare_dns_record"):
        if reader.known(record, "proxied") is not True:
            continue
        for target in _origins(reader, record.address):
            out.setdefault(target, []).append(record.address)
    for front in reader.of_type(*_CLOUDFLARE_FRONTS, "aws_cloudfront_distribution"):
        name = "origin" if front.type == "aws_cloudfront_distribution" else None
        for target in _origins(reader, front.address, name):
            out.setdefault(target, []).append(front.address)
    return {k: list(dict.fromkeys(v)) for k, v in out.items()}


def _origins(reader: GraphReader, address: str, name: str | None = None) -> list[str]:
    """Return what a front points at, going through an elastic IP to its instance."""
    out: list[str] = []
    for target in reader.references(address, name):
        kind = reader.graph.resources[target].type
        if kind == "aws_eip":
            out.extend(reader.references(target, "instance"))
        elif not kind.startswith("cloudflare_") and kind != "aws_acm_certificate":
            out.append(target)
    return out
