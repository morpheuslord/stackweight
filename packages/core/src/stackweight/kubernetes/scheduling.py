"""Which node pools a pod may run on: node selectors, affinity, taints and Fargate profiles.

Only rules that decide are read; preferences do not change how many nodes are needed. A rule
about a label that the cloud sets and the code cannot show (a GPU model, a CPU family) is
taken as met, so it never makes pods look stuck that would run.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from stackweight.kubernetes.pods import as_list, mappings
from stackweight.kubernetes.pools import FargateRule, NodePool, is_arm
from stackweight.models.values import Unknown

__all__ = ["allowed_pools", "asks_virtual_node", "fargate_profile", "node_labels", "tolerated"]

_CLOUD_LABELS: Final = (
    "node.kubernetes.io/",
    "beta.kubernetes.io/",
    "topology.kubernetes.io/",
    "failure-domain.beta.kubernetes.io/",
    "karpenter.",
    "eks.amazonaws.com/",
    "k8s.amazonaws.com/",
    "kubernetes.azure.com/",
    "cloud.google.com/",
    "topology.gke.io/",
    "topology.ebs.csi.aws.com/",
    "nvidia.com/",
    "feature.node.kubernetes.io/",
)


def node_labels(pool: NodePool, region: str | None) -> dict[str, str]:
    """Return the labels a pool's nodes are known to carry."""
    system = "windows" if pool.windows else "linux"
    out = {"kubernetes.io/os": system, "beta.kubernetes.io/os": system}
    if not isinstance(pool.machine, Unknown):
        arch = "arm64" if is_arm(pool.cloud, pool.machine) else "amd64"
        out |= {"kubernetes.io/arch": arch, "beta.kubernetes.io/arch": arch}
        out |= {
            "node.kubernetes.io/instance-type": pool.machine,
            "beta.kubernetes.io/instance-type": pool.machine,
        }
    if region is not None:
        out |= {
            "topology.kubernetes.io/region": region,
            "failure-domain.beta.kubernetes.io/region": region,
        }
    return out | dict(pool.labels)


def _met(rule: Mapping[str, Any], labels: Mapping[str, str], zones: Sequence[str]) -> bool:
    key, operator = str(rule.get("key")), str(rule.get("operator") or "In")
    values = [str(v) for v in as_list(rule.get("values"))]
    if key.endswith("/zone") and zones:
        inside = any(z in values for z in zones)
        return {"In": inside, "NotIn": any(z not in values for z in zones)}.get(operator, True)
    have = labels.get(key)
    if have is None and (key.startswith(_CLOUD_LABELS) or key.endswith("kubernetes.io/arch")):
        return True
    if operator == "In":
        return have in values
    if operator == "NotIn":
        return have not in values
    if operator == "Exists":
        return have is not None
    if operator == "DoesNotExist":
        return have is None
    return True  # Gt and Lt compare numbers a cloud sets


def tolerated(
    taints: Sequence[tuple[str, str, str]], tolerations: Sequence[Mapping[str, Any]]
) -> bool:
    """Whether a pod with ``tolerations`` may be scheduled on nodes with ``taints``."""
    for key, value, effect in taints:
        if effect == "PreferNoSchedule":
            continue
        for rule in tolerations:
            if rule.get("effect") not in (None, "", effect):
                continue
            if rule.get("key") in (None, "") and rule.get("operator") == "Exists":
                break
            if rule.get("key") != key:
                continue
            if rule.get("operator") == "Exists" or str(rule.get("value") or "") == value:
                break
        else:
            return False
    return True


def allowed_pools(
    attributes: Mapping[str, Any], pools: Sequence[NodePool], region: str | None
) -> tuple[int, ...]:
    """Return the indices of the pools that may run a workload's pods.

    Args:
        attributes: The workload's attributes (``node_selector``, ``required_nodes`` and
            ``tolerations``).
        pools: The cluster's pools.
        region: The cluster's region.
    """
    selector: Mapping[str, Any] = attributes.get("node_selector") or {}
    terms = [mappings(t) for t in as_list(attributes.get("required_nodes"))]
    tolerations = mappings(attributes.get("tolerations"))
    out: list[int] = []
    for index, pool in enumerate(pools):
        labels = node_labels(pool, region)
        wanted = [{"key": k, "operator": "In", "values": [v]} for k, v in selector.items()]
        if not all(_met(rule, labels, pool.zone_names) for rule in wanted):
            continue
        if terms and not any(all(_met(r, labels, pool.zone_names) for r in t) for t in terms):
            continue
        if labels["kubernetes.io/os"] == "windows" and "kubernetes.io/os" not in selector:
            continue  # a pod that names no system runs a Linux image
        if tolerated(pool.taints, tolerations):
            out.append(index)
    return tuple(out)


def asks_virtual_node(attributes: Mapping[str, Any]) -> bool:
    """Whether a workload's pods go to AKS virtual nodes: they select that kind of node."""
    selector = attributes.get("node_selector") or {}
    return selector.get("type") == "virtual-kubelet"


def fargate_profile(
    rules: Sequence[FargateRule], namespace: str, labels: Mapping[str, Any]
) -> str | None:
    """Return the EKS Fargate profile that takes a workload's pods, if one does."""
    for rule in rules:
        wanted = rule.labels.items()
        if rule.namespace == namespace and all(str(labels.get(k)) == v for k, v in wanted):
            return rule.profile
    return None
