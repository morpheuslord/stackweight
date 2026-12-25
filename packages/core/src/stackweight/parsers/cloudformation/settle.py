"""Settle what CloudFormation declares in another place or shape than Terraform does.

A mixed Auto Scaling group lists its instance types in overrides, a global table lists its own
region among its replicas, and a cluster's capacity providers may be a resource of their own.
What a resource takes from one it refers to (a group's launch template, a replica's source) is
the same for every format and is in the catalog's ``links.yaml``.
"""

from __future__ import annotations

from typing import Any

from stackweight.models.values import AttrValue, Source
from stackweight.parsers.mapped.build import Built

__all__ = ["settle"]


def settle(built: Built) -> None:
    """Rewrite those attributes of the resources built from a group of templates."""
    _share_cluster_strategy(built)
    for address, resource in list(built.resources.items()):
        if resource.type == "aws_autoscaling_group":
            _first_override(built, address)
        if resource.type == "aws_dynamodb_table" and "replica" in resource.attributes:
            _other_regions(built, address)


def _first_override(built: Built, address: str) -> None:
    """Take a mixed group's first instance type, saying that the others are left out."""
    resource = built.resources[address]
    policy = resource.attributes.get("mixed_instances_policy")
    types = _override_types(policy.value if policy is not None else None)
    if policy is None or not types or "instance_type" in resource.attributes:
        return
    others = f" of {len(types)} it may use" if len(types) > 1 else ""
    reason = f"priced on demand as {types[0]}, the first instance type{others}"
    value = AttrValue(value=types[0], source=Source.ASSUMED, reason=reason, origin=policy.origin)
    built.resources[address] = resource.model_copy(
        update={"attributes": {**resource.attributes, "instance_type": value}}
    )


def _override_types(policy: Any) -> list[str]:  # noqa: ANN401
    try:
        overrides = policy[0]["launch_template"][0]["override"]
    except (KeyError, IndexError, TypeError):
        return []
    found = [o.get("instance_type") for o in overrides if isinstance(o, dict)]
    return [t for t in found if isinstance(t, str) and "${" not in t]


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


def _share_cluster_strategy(built: Built) -> None:
    """Give a cluster the capacity providers a separate association resource sets."""
    for edge in built.edges:
        source = built.resources[edge.source]
        target = built.resources.get(edge.target)
        if (
            source.type != "aws_ecs_cluster_capacity_providers"
            or target is None
            or target.type != "aws_ecs_cluster"
        ):
            continue
        name = "default_capacity_provider_strategy"
        value = source.attributes.get(name)
        if value is not None and name not in target.attributes:
            built.resources[edge.target] = target.model_copy(
                update={"attributes": {**target.attributes, name: value}}
            )
