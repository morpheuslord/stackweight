"""Pods whose nodes must start before they can: a spike on an EKS cluster, described twice.

The simulator does what the cluster does, one pod at a time. The pod autoscaler decides, the
scheduler puts a pod on a node with room, and pods without one wait. The node autoscaler looks for
those every ten seconds and starts as many nodes as they need, up to the group's maximum. In a
cluster whose nodes are fixed, they wait for ever.
"""

from __future__ import annotations

import math
import random
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Final

from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from support.shape_simulator import Counted, Cpu, World
from support.shapes import document, milliseconds
from support.small_clusters import WEB
from support.small_systems import write
from support.spikes import SPIKES, Spike, _jump, _Scaler, _servers

__all__ = ["SIZES", "nodes"]

SIZES: Final = {0.5: 3, 0.8: 2, 1.6: 1}
"""Pods of so many CPUs that one m7i.large takes: 1.93 of its 2 CPUs are for pods, of which the
network agent and kube-proxy ask for 0.15 and a CoreDNS pod for 0.1."""
NODES: Final = "aws_eks_node_group.general"
_SCAN = 10.0
"""How often the node autoscaler looks."""

_CODE = """
provider "aws" {{ region = "ap-south-1" }}
resource "aws_eks_cluster" "shop" {{
  name    = "shop"
  version = "1.35"
}}
resource "aws_eks_node_group" "general" {{
  cluster_name   = aws_eks_cluster.shop.name
  instance_types = ["m7i.large"]
  scaling_config {{
    min_size     = {least}
    desired_size = {least}
    max_size     = {most}
  }}
}}
"""
_OBJECTS = """
apiVersion: apps/v1
kind: Deployment
metadata: {{name: web, namespace: shop}}
spec:
  replicas: {start}
  selector: {{matchLabels: {{app: web}}}}
  template:
    metadata: {{labels: {{app: web}}}}
    spec:
      containers:
        - name: web
          image: registry.example.com/web:1
          resources:
            requests: {{cpu: "{cpu}", memory: 256Mi}}
            limits: {{cpu: "{cpu}", memory: 512Mi}}
---
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata: {{name: web, namespace: shop}}
spec:
  scaleTargetRef: {{apiVersion: apps/v1, kind: Deployment, name: web}}
  minReplicas: {start}
  maxReplicas: {most}
  metrics:
    - type: Resource
      resource: {{name: cpu, target: {{type: Utilization, averageUtilization: {target}}}}}
"""


def _stack(**given: object) -> ParsedStack:
    nodes = {"least": given.pop("fewest_nodes"), "most": given.pop("most_nodes")}
    files = {"infra/main.tf": _CODE.format(**nodes), "k8s/web.yaml": _OBJECTS.format(**given)}
    with tempfile.TemporaryDirectory() as folder:
        return parse_stack(write(Path(folder), files), ParseOptions())


class _Cluster:
    """Nodes with room for ``each`` pods; a pod starts once it has a place."""

    def __init__(
        self, world: World, nodes: int, each: int, most: int, pods: int, starts: float
    ) -> None:
        self.world, self.each, self.most, self.node_starts = world, each, most, starts
        self.nodes, self.coming, self.placed, self.pending = nodes, 0, pods, 0
        self.starts: Callable[[], None] = lambda: None
        self.series = [(0.0, float(nodes))]
        world.at(_SCAN, self._look)

    def place(self) -> None:
        """Find a node for one more pod."""
        self.pending += 1
        self._fill()

    def _fill(self) -> None:
        while self.pending and self.placed < self.nodes * self.each:
            self.pending -= 1
            self.placed += 1
            self.starts()

    def _look(self) -> None:
        short = self.pending - self.coming * self.each
        more = min(math.ceil(short / self.each), self.most - self.nodes - self.coming)
        for _ in range(max(0, more)):
            self.coming += 1
            self.world.at(self.world.now + self.node_starts, self._join)
        self.world.at(self.world.now + _SCAN, self._look)

    def _join(self) -> None:
        self.coming -= 1
        self.nodes += 1
        self.series.append((self.world.now, float(self.nodes)))
        self._fill()


class _Placed(_Scaler):
    """An autoscaler whose pods need a place before they start."""

    cluster: _Cluster

    def begin(self) -> None:
        self.cluster.starts = lambda: self.world.at(self.world.now + self.ready_after, self._join)
        super().begin()

    def _start(self) -> None:
        self.cluster.place()


def nodes(rng: random.Random) -> Spike:
    """A pod autoscaler on a node group that grows, or on nodes of a fixed number."""
    cpu = rng.choice(list(SIZES))
    each, start = SIZES[cpu], rng.randint(2, 6)
    work = rng.uniform(0.02, 0.08)
    usual = rng.uniform(0.3, 0.5) * start * cpu / work
    times = rng.uniform(2, 5)
    target, ready = rng.choice([50, 60, 70]), rng.uniform(10, 60)
    most = math.ceil(start * times * rng.uniform(0.9, 1.8))
    fewest = max(1, math.ceil(start / each)) + rng.randint(0, 1)
    fixed = rng.random() < 0.3
    room = max(fewest, math.ceil(most / each * rng.uniform(0.6, 1.3)))
    if fixed:
        fewest = room = fewest + rng.randint(0, 2)
    waiting, starts = rng.choice([50, 200]), rng.uniform(40, 240)

    def setup(world: World, rate: Callable[[float], float], lasts: float, counted: Counted) -> None:
        scaler = _Placed(world, start, most, target, 15.0, 30.0, ready, 1, float, lambda: None,
                         start, pods=True)  # fmt: skip
        scaler.cluster = _Cluster(world, fewest, each, room, start, starts)
        _servers(world, rate, lasts, counted, cpu=lambda: Cpu(world, 2, cpu * 0.1), cores=cpu,
                 work=work, waiting=waiting, scaler=scaler)  # fmt: skip
        counted.series["nodes"] = scaler.cluster.series

    steps = [{"do": "compute", "time": milliseconds(work)}]
    return Spike(
        "pods and their nodes under a spike", usual, usual * times, **_jump(rng), setup=setup,
        definition=document(
            {"go": {"rate": str(usual), "request": {"at": WEB, "steps": steps}}},
            [{"target": WEB, "queue_limit": waiting, "ready_after": ready},
             {"target": NODES, "ready_after": starts}],
        ),
        resources=[], pool=WEB, nodes=NODES,
        code=_stack(start=start, cpu=cpu, most=most, target=target, fewest_nodes=fewest,
                    most_nodes=room),
        known={"cpu": cpu, "start": start, "work": work, "times": times, "target": target,
               "ready": ready, "most": most, "fewest": fewest, "room": room, "fixed": fixed,
               "waiting": waiting, "starts": starts},
    )  # fmt: skip


SPIKES["nodes"] = nodes
