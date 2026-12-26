"""The instance type of a mixed Auto Scaling group, whichever format declares it.

The overrides of a mixed group replace the type in its launch template, and an on-demand
instance is of the first one that is available, so the first is what the group is priced as. See
https://docs.aws.amazon.com/autoscaling/ec2/userguide/allocation-strategies.html.
"""

from __future__ import annotations

from typing import Any, Final

from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source

__all__ = ["with_first_type"]

_GROUP: Final = "aws_autoscaling_group"


def with_first_type(resource: Resource) -> Resource:
    """Return a mixed group with its first instance type, saying that the others are left out."""
    policy = resource.attributes.get("mixed_instances_policy")
    if resource.type != _GROUP or policy is None or "instance_type" in resource.attributes:
        return resource
    types = _override_types(policy.value)
    if not types:
        return resource
    others = f" of {len(types)} it may use" if len(types) > 1 else ""
    reason = f"priced on demand as {types[0]}, the first instance type{others}"
    value = AttrValue(value=types[0], source=Source.ASSUMED, reason=reason, origin=policy.origin)
    return resource.model_copy(
        update={"attributes": {**resource.attributes, "instance_type": value}}
    )


def _override_types(policy: Any) -> list[str]:  # noqa: ANN401
    try:
        overrides = policy[0]["launch_template"][0]["override"]
    except (KeyError, IndexError, TypeError):
        return []
    found = [o.get("instance_type") for o in overrides if isinstance(o, dict)]
    return [t for t in found if isinstance(t, str) and "${" not in t]
