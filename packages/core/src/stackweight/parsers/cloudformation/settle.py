"""Settle what CloudFormation declares in another place or shape than Terraform does.

A global table lists its own region among its replicas. What a resource takes from one it refers to
(a group's launch template, a replica's source) is the same for every format and is in the
catalog's ``links.yaml``.
"""

from __future__ import annotations

from stackweight.parsers.mapped.build import Built

__all__ = ["settle"]


def settle(built: Built) -> None:
    """Rewrite those attributes of the resources built from a group of templates."""
    for address, resource in list(built.resources.items()):
        if resource.type == "aws_dynamodb_table" and "replica" in resource.attributes:
            _other_regions(built, address)


def _other_regions(built: Built, address: str) -> None:
    """Leave a global table's own region out of its replicas, as Terraform writes them."""
    resource = built.resources[address]
    replicas, region = resource.attributes["replica"], resource.placement.region.value
    if not isinstance(replicas.value, list) or region is None:
        return
    others = [
        r for r in replicas.value if not isinstance(r, dict) or r.get("region_name") != region
    ]
    attributes = {k: v for k, v in resource.attributes.items() if k != "replica"}
    if others:
        attributes["replica"] = replicas.model_copy(update={"value": others})
    built.resources[address] = resource.model_copy(update={"attributes": attributes})
