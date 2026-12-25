"""The cluster that objects need when the stack does not say which one they run on.

Manifests name no cloud, region or machine, and without them no node, disk or load balancer
has a price. So each set of objects that has no cluster of its own gets a
``kubernetes_cluster`` resource whose ``cloud``, ``region`` and ``node_type`` are unknown and can
be filled in: in the app, in a scenario, or with ``--cluster`` on the command line. The cloud
and the service that runs the cluster are assumed when the objects themselves show them, such as
a StorageClass of the EBS driver, and the clue is given as the reason.
A stack with one cluster needs no choice, unless the objects are made for another cloud; one
with several has to say which.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from stackweight.kubernetes.describe import WORKLOAD_TYPES
from stackweight.kubernetes.karpenter import picks_nodes
from stackweight.kubernetes.machine_groups import clusters_in
from stackweight.kubernetes.pools import CLUSTER_TYPES, Cluster
from stackweight.kubernetes.services import (
    CLOUD_OF,
    OWN_HARDWARE,
    SELF_MANAGED,
    Clue,
    ServiceName,
    clue_in,
    managed_service,
)
from stackweight.kubernetes.states import CHOICE_TYPE
from stackweight.models.parsed_stack import ParsedStack, UnknownRecord
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Source

__all__ = ["ClusterChoice", "folder_of", "scope_of", "with_cluster_choice"]

_MODULES: Final = re.compile(r"(?:module\.[^.]+\.)+$")
_TYPE: Final = re.compile(r"(?:^|[.:])((?:kubernetes|helm|kubectl)_[a-z0-9_]+\.)")
_NEEDS: Final = WORKLOAD_TYPES | {
    "kubernetes_gateway",
    "kubernetes_ingress",
    "kubernetes_persistent_volume_claim",
}
_ASK: Final = {
    "cloud": (
        "no cluster in the stack for these objects; say which service runs them: aws for EKS, "
        "azure for AKS, gcp for GKE, or service=self-managed with the cloud your machines are "
        "on, or own for hardware of your own"
    ),
    "region": "no cluster in the stack; say which region it runs in",
    "node_type": (
        "no cluster in the stack; say which machine type its nodes are, such as m7i.large, "
        "Standard_D4s_v5 or e2-standard-4 (or fargate or autopilot to pay per pod)"
    ),
}
_ASK_OWN: Final = {
    "node_cpu": "say how many cores one of your machines has",
    "node_memory_gib": "say how much memory one of your machines has, in GiB",
    "node_monthly_usd": "say what one of your machines costs a month",
}
"""What to ask about hardware that no price list knows."""
_NODE_KEYS: Final = frozenset({"node_type", "nodes", "min_nodes", "max_nodes"})


class ClusterChoice(BaseModel):
    """What a person says about the cluster that the stack leaves out.

    Attributes:
        service: Who runs it: ``eks``, ``aks`` or ``gke``, or ``self-managed`` for a cluster of
            one's own (kubeadm, k3s, RKE2). Without it, the managed service of the cloud.
        cloud: The cloud its machines are on, or ``own`` for hardware of one's own.
        region: The cloud's region code.
        node_type: The machine type of its nodes; ``fargate`` or ``autopilot`` for a cluster
            that bills pods.
        nodes: A fixed number of nodes; without it the pods decide.
        min_nodes: The fewest nodes an autoscaler keeps.
        max_nodes: The most nodes it starts.
        control_planes: Machines that run a self-managed control plane; one when not given.
        node_cpu: Cores of one machine, on hardware of one's own.
        node_memory_gib: Its memory.
        node_monthly_usd: What it costs a month.
        cluster: With several clusters in the stack, the address of the one to use.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    service: ServiceName | None = None
    cloud: Literal["aws", "azure", "gcp", "own"] | None = None
    region: str | None = Field(default=None, min_length=1, max_length=60)
    node_type: str | None = Field(default=None, min_length=1, max_length=80)
    nodes: int | None = Field(default=None, ge=1, le=20_000)
    min_nodes: int | None = Field(default=None, ge=1, le=20_000)
    max_nodes: int | None = Field(default=None, ge=1, le=20_000)
    control_planes: int | None = Field(default=None, ge=0, le=9)
    node_cpu: int | None = Field(default=None, ge=1, le=2_000)
    node_memory_gib: float | None = Field(default=None, gt=0, le=50_000)
    node_monthly_usd: float | None = Field(default=None, ge=0, le=1_000_000)
    cluster: str | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode="after")
    def _agrees(self) -> Self:
        home = CLOUD_OF.get(self.service or "")
        if home is not None and self.cloud not in (None, home):
            msg = f"{self.service} runs on {home}, not on {self.cloud}"
            raise ValueError(msg)
        return self

    def given(self) -> dict[str, JSONValue]:
        """Return the settings that are set."""
        return {k: v for k, v in self.model_dump(mode="json").items() if v is not None}


def scope_of(resource: Resource) -> str:
    """Return the part of an address before the resource's type and module path.

    Objects with the same scope were declared by one root and run on one cluster.
    """
    match = _TYPE.search(resource.address)
    before = resource.address[: match.start(1)] if match is not None else ""
    return _MODULES.sub("", before)


def folder_of(scope: str) -> str:
    """Return the directory of a scope such as ``kubernetes.overlays/prod:``."""
    return scope.removeprefix("kubernetes.").rstrip(":.")


def _given(choices: Mapping[str, ClusterChoice], scope: str) -> dict[str, JSONValue]:
    """Return what was said for a scope such as ``kubernetes.overlays/prod:``."""
    choice = choices.get(folder_of(scope)) or choices.get("")
    return choice.given() if choice is not None else {}


def _data_cluster(resources: Iterable[Resource]) -> tuple[str, Resource] | None:
    """Return the cloud of a cluster that is looked up, not declared, when there is just one."""
    found = [r for r in resources if r.type in CLUSTER_TYPES and r.mode == "data"]
    return (CLUSTER_TYPES[found[0].type], found[0]) if len(found) == 1 else None


def _described(
    objects: list[Resource],
    looked_up: tuple[str, Resource] | None,
    given: Mapping[str, JSONValue],
    clue: Clue,
) -> dict[str, AttrValue]:
    """Return the cluster as far as the objects, a looked-up cluster and the person say."""
    out = {name: AttrValue.unknown(reason) for name, reason in _ASK.items()}
    service = given.get("service")
    if looked_up is not None:
        cloud, source = looked_up
        out["cloud"] = AttrValue(value=cloud, source=Source.DERIVED)
        out["service"] = AttrValue(value=managed_service(cloud), source=Source.DERIVED)
        if not source.placement.region.is_unknown:
            out["region"] = source.placement.region
    elif isinstance(service, str) and service in CLOUD_OF:
        out["cloud"] = AttrValue(value=CLOUD_OF[service], source=Source.DERIVED)
    elif clue.cloud is not None:
        out["cloud"] = AttrValue(value=clue.cloud, source=Source.ASSUMED, reason=clue.cloud_why)
    if clue.service is not None and looked_up is None:
        why = clue.service_why
        out["service"] = AttrValue(value=clue.service, source=Source.ASSUMED, reason=why)
    cloud_now = given.get("cloud", out["cloud"].value)
    if "service" not in out and "service" not in given and isinstance(cloud_now, str):
        why = "the cloud's own service is assumed; give service=self-managed for your machines"
        if cloud_now != OWN_HARDWARE:
            out["service"] = AttrValue(
                value=managed_service(cloud_now), source=Source.ASSUMED, reason=why
            )
    if cloud_now == OWN_HARDWARE:
        del out["region"], out["node_type"]
        out |= {name: AttrValue.unknown(reason) for name, reason in _ASK_OWN.items()}
        out["service"] = AttrValue(value=SELF_MANAGED, source=Source.DERIVED)
    elif any(picks_nodes(r) for r in objects) and cloud_now in (None, "aws"):
        out.pop("node_type", None)  # the NodePool says what the machines are like
    return out


def _clue(objects: list[Resource], setup: list[Resource]) -> Clue:
    """Return what gives the cluster away: the objects, or how the stack installs one.

    A kubeadm file sits beside the manifests, seldom among them, so it speaks for every set of
    objects that shows no service itself.
    """
    clue = clue_in(objects)
    installed = clue_in(setup)
    if clue.service is not None or installed.service is None:
        return clue
    return replace(clue, service=installed.service, service_why=installed.service_why)


def _attributes(
    objects: list[Resource],
    clue: Clue,
    clusters: Mapping[str, Cluster],
    looked_up: tuple[str, Resource] | None,
    given: Mapping[str, JSONValue],
) -> dict[str, AttrValue] | None:
    """Return what the objects' cluster is, or ``None`` when the stack settles it."""
    there = [a for a, c in clusters.items() if clue.cloud in (None, c.cloud)]
    out: dict[str, AttrValue]
    if len(clusters) > 1 and not given.keys() - {"cluster"}:
        reason = f"the stack has {len(clusters)} clusters; say which one runs this: "
        out = {"cluster": AttrValue.unknown(reason + ", ".join(list(clusters)[:5]))}
        if clue.cloud is not None and len(there) == 1:
            reason = f"{clue.cloud_why}, and only this cluster is on that cloud"
            out["cluster"] = AttrValue(value=there[0], source=Source.ASSUMED, reason=reason)
    elif there and not given:
        return None
    elif "cluster" in given:
        out = {}
    elif len(there) == 1 and given.keys() <= _NODE_KEYS:
        reason = "the only cluster of the stack"
        out = {"cluster": AttrValue(value=there[0], source=Source.DERIVED, reason=reason)}
    else:
        out = _described(objects, looked_up, given, clue)
    for name, value in given.items():
        out[name] = AttrValue(value=value, source=Source.OVERRIDE)
    return out


def _needs_cluster(resource: Resource) -> bool:
    """Whether what the object costs depends on the cluster it is applied to."""
    if resource.type == "kubernetes_service":
        kind = resource.attributes.get("service_type")
        return kind is not None and kind.value == "LoadBalancer"
    return resource.type in _NEEDS


def with_cluster_choice(
    stack: ParsedStack, choices: Mapping[str, ClusterChoice] | None = None
) -> ParsedStack:
    """Return ``stack`` with a cluster to fill in for each set of objects that needs one.

    Args:
        stack: The merged stack of every root.
        choices: What the person already said, by the root directory of the objects; ``""``
            is for every root without an answer of its own.
    """
    scopes: dict[str, list[Resource]] = {}
    for resource in stack.resources:
        if resource.provider == "kubernetes" and resource.mode == "managed":
            scopes.setdefault(scope_of(resource), []).append(resource)
    needing = {s: rs for s, rs in scopes.items() if any(_needs_cluster(r) for r in rs)}
    if not needing:
        return stack
    found = clusters_in({r.address: r for r in stack.resources}, stack.edges)
    clusters = {c.address: c for c in found}
    looked_up = _data_cluster(stack.resources)
    setup = [r for r in stack.resources if r.type == "kubernetes_kubeadm_configuration"]
    resources, unknowns = list(stack.resources), list(stack.unknowns)
    for scope, objects in sorted(needing.items()):
        address = f"{scope}{CHOICE_TYPE}.cluster"
        given = _given(choices or {}, scope)
        attributes = _attributes(objects, _clue(objects, setup), clusters, looked_up, given)
        if attributes is None:
            continue
        resources.append(
            Resource(
                address=address,
                provider="kubernetes",
                type=CHOICE_TYPE,
                name="cluster",
                attributes=attributes,
                deployment=objects[0].deployment,
            )
        )
        unknowns += [
            UnknownRecord(address=address, attribute=n, reason=v.reason or "", fillable=True)
            for n, v in attributes.items()
            if v.is_unknown
        ]
    return stack.model_copy(
        update={
            "resources": sorted(resources, key=lambda r: r.address),
            "unknowns": sorted(
                unknowns, key=lambda u: (u.address or "", u.attribute or "", u.reason)
            ),
        }
    )
