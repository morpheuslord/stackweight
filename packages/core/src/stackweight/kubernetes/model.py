"""What fitting a cluster's pods onto its nodes gives, as part of an estimate."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from stackweight.kubernetes.services import ServiceName
from stackweight.pricing.money import Amount

__all__ = ["ClusterFit", "PoolFit", "WaitingPods", "WorkloadFit"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PoolFit(_Model):
    """A node pool and how full its nodes are.

    Attributes:
        address: The resource that declares the pool and carries its cost.
        machine: The machine type; ``None`` when it is not known.
        nodes: Nodes on average over the month; ``None`` when it cannot be worked out.
        nodes_lowest: Nodes in the quietest hour of the day.
        nodes_highest: Nodes in the busiest hour of the day.
        limit: Most nodes the pool can have; ``None`` for no limit.
        sized_by_pods: Whether the pods decide the count, not the code.
        node_cpu: Cores one node leaves for pods.
        node_memory_gib: Memory one node leaves for pods.
        node_pods: Most pods on one node.
        cpu_share: Share of the nodes' cores that pods ask for.
        memory_share: Share of the nodes' memory that pods ask for.
        monthly_usd: What the nodes cost; ``None`` when unpriced.
        reason: Why the count is not known, or what it assumes.
    """

    address: str
    machine: str | None = None
    nodes: float | None = None
    nodes_lowest: int | None = None
    nodes_highest: int | None = None
    limit: int | None = None
    sized_by_pods: bool = False
    node_cpu: float | None = None
    node_memory_gib: float | None = None
    node_pods: int | None = None
    cpu_share: float | None = None
    memory_share: float | None = None
    monthly_usd: Amount | None = None
    reason: str | None = None


class WorkloadFit(_Model):
    """A workload and its share of the cluster.

    Attributes:
        address: The workload.
        pods: Pods that run, on average over the month; pods without a node are not among them.
        cpu: Cores all its pods ask for.
        memory_gib: Memory all its pods ask for.
        runs_on: The pools its pods are on, or the resource its pods are billed as.
        monthly_usd: Its share of the nodes' cost by what it asks for, or the bill of its
            pods. It is part of the pools' cost, not on top of it; ``None`` when unknown.
        note: What the pod count assumes or leaves out.
    """

    address: str
    pods: float = Field(ge=0)
    cpu: float = Field(ge=0)
    memory_gib: float = Field(ge=0)
    runs_on: list[str] = []
    monthly_usd: Amount | None = None
    note: str | None = None


class WaitingPods(_Model):
    """Pods that find no node in the busiest hour, and why."""

    address: str
    pods: int
    reason: str


class ClusterFit(_Model):
    """The pods of one cluster on its nodes.

    Attributes:
        address: The cluster.
        service: Who runs it: ``eks``, ``aks``, ``gke`` or ``self-managed``.
        cloud: The cloud its nodes are on, or ``own`` for hardware of the person's own.
        pools: Its node pools.
        workloads: Its workloads, dearest first.
        unused_usd: The nodes' cost that no workload asks for: room left over, what the
            system keeps and the cloud's own pods.
        waiting: Pods without a node.
        notes: Assumptions behind the figures.
    """

    address: str
    service: ServiceName
    cloud: str
    pools: list[PoolFit] = []
    workloads: list[WorkloadFit] = []
    unused_usd: Amount | None = None
    waiting: list[WaitingPods] = []
    notes: list[str] = []
