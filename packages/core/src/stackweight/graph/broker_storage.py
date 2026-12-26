"""Tell a Kafka cluster how its brokers' disks grow.

Application Auto Scaling holds the limit and the target on resources of their own. The cost of the
cluster rests on both, so they become attributes of the cluster.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Final

from stackweight.catalog.activation import plain_attributes
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source

__all__ = ["STORAGE_MOST", "STORAGE_TARGET", "with_storage_policies"]

STORAGE_MOST: Final = "storage_autoscaling_max"
"""The most GiB each broker's volume grows to."""
STORAGE_TARGET: Final = "storage_autoscaling_target"
"""The percentage of it in use at which it grows."""
_CLUSTER: Final = "aws_msk_cluster"
_TARGET: Final = "aws_appautoscaling_target"
_POLICY: Final = "aws_appautoscaling_policy"


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _wanted(policy: Resource) -> float | None:
    found = plain_attributes(policy.attributes).get("target_tracking_scaling_policy_configuration")
    if isinstance(found, list):
        found = found[0] if found else None
    return _number(found.get("target_value")) if isinstance(found, Mapping) else None


def with_storage_policies(
    resources: Mapping[str, Resource], edges: Iterable[Edge]
) -> dict[str, Resource]:
    """Return ``resources`` with the storage scaling of each Kafka cluster written on it."""
    out = dict(resources)
    if not any(r.type == _CLUSTER for r in resources.values()):
        return out
    links = [
        (e.source, e.target) for e in edges
        if e.kind is EdgeKind.REFERENCE and e.source in out and e.target in out
        and out[e.source].type in (_TARGET, _POLICY)
    ]  # fmt: skip
    owner = {
        a: b for a, b in links if out[a].type == _TARGET and out[b].type == _CLUSTER
    }  # fmt: skip
    for target, cluster in sorted(owner.items()):
        most = _number(plain_attributes(out[target].attributes).get("max_capacity"))
        wanted = next(
            (
                found
                for a, b in links
                if out[a].type == _POLICY and b in (target, cluster)
                if (found := _wanted(out[a])) is not None
            ),
            None,
        )
        if most is None or wanted is None:
            continue
        reason = f"from {target}"
        added = {
            STORAGE_MOST: AttrValue(value=most, source=Source.DERIVED, reason=reason),
            STORAGE_TARGET: AttrValue(value=wanted, source=Source.DERIVED, reason=reason),
        }
        old = out[cluster]
        out[cluster] = old.model_copy(update={"attributes": {**added, **old.attributes}})
    return out
