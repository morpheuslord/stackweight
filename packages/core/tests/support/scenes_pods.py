"""Matrix 6: pods that scale, from every way to write them.

The usual workload: pods that ask for half a CPU and may use one, 100 ms of work a request. At a
target of 60% of what it asks for, a pod is worth ``0.6 x 0.5 / 0.1 = 3`` requests a second: four
a second need two of them, and 24 need eight.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Any, Final

from support import scaling_code as code
from support.autoscalers import (
    Behaviour,
    Keda,
    NodeAutoscaler,
    PodAutoscaler,
    PodMetric,
)
from support.fleet import Balancer, Fleet, Machine
from support.matrix import Check, close
from support.scaling_scenes import Part, Played, Scene
from support.scenes_machines import HOUR, definition
from support.shape_simulator import World

__all__ = ["CLUSTER", "NODE", "PODS", "WEB", "pods", "scenes", "workload"]

WEB: Final = "kubernetes.kubernetes_deployment.shop/web"
IN_TERRAFORM: Final = "kubernetes_deployment.web"
NODE: Final = 0.10605 + 20 * 0.0912 / 730
"""m7i.large in Mumbai with the 20 GB of gp3 a node group gives it."""
CLUSTER: Final = 0.10
"""The control plane of EKS, an hour."""

WORK: Final = 0.1
USUAL: Final = 4.0
READY: Final = 20.0
PODS: Final = ((0.0, 1.0), (600.0, 1.0), (660.0, 6.0), (1500.0, 6.0), (1560.0, 1.0), (2880.0, 1.0))
"""Ten minutes as usual, a minute to rise to six times as much, 14 there, and back."""
CPU: Final = PodMetric("cpu", 60, 0.5)
_MANY: Final = 24
"""Runs where the average hangs on one minute: on how soon the autoscaler notices the rise."""


def pods(world: World, **given: Any) -> Fleet:
    """Return the usual pods, behind a Service that picks one at random."""
    usual: dict[str, Any] = {
        "count": 2, "cores": 1, "quota": 1.0, "host_cores": 2, "work": WORK, "ready_after": READY,
        "balancer": Balancer(drain=30.0),
    }  # fmt: skip
    return Fleet(world, **{**usual, **given})


def workload(
    *metrics: PodMetric,
    least: int = 2,
    most: int = 12,
    address: str = WEB,
    given: dict[str, Any] | None = None,
    **more: Any,
) -> Part:
    """Return the usual pods behind an HPA."""
    return Part(
        address,
        partial(pods, **{"count": least, **(given or {})}),
        lambda f, _slow: PodAutoscaler(f, least, most, metrics or (CPU,), **more),
    )


def _at(address: str = WEB, usual: float = USUAL, **more: Any) -> dict[str, Any]:
    return definition(address, usual, **{"work": WORK, "ready": READY, **more})


def _plain(*objects: str) -> code.Files:
    return {f"k8s/{n}.yaml": text for n, text in enumerate(objects)}


def _never_removes(
    scene: Scene, _stack: object, found: Any, _stages: Played
) -> list[Check]:  # fmt: skip
    """The count never goes down."""
    pool = next((p for p in found.timeline.pools if p.address == WEB), None)
    serving = pool.serving if pool is not None else [0.0]
    return [close("pods at the end, against the most", serving[-1], max(serving), 0, "by hand"),
            Check("there is a count", pool is not None, str(pool is not None), "True",
                  "rule")]  # fmt: skip


def _formats() -> list[Scene]:
    chart = code.helm(
        {"web": code.deployment(replicas="{{ .Values.replicas }}"), "service": code.service(),
         "hpa": "{{- if .Values.autoscaling.enabled }}" + code.hpa(
             code.cpu_metric("{{ .Values.autoscaling.cpu }}"),
             least="{{ .Values.autoscaling.min }}", most="{{ .Values.autoscaling.max }}")
         + "{{- end }}\n"},
        "replicas: 1\nautoscaling: {enabled: false, min: 1, max: 1, cpu: 80}\n",
        "replicas: 2\nautoscaling: {enabled: true, min: 2, max: 12, cpu: 60}\n",
    )  # fmt: skip
    overlay = code.kustomize(
        {"web": code.deployment(), "service": code.service(), "hpa": code.hpa(most=3)},
        code.hpa_patch({"/spec/maxReplicas": "12"}),
    )
    terraform = """
provider "kubernetes" {
  config_path = "~/.kube/config"
}
resource "kubernetes_deployment" "web" {
  metadata {
    name      = "web"
    namespace = "shop"
  }
  spec {
    replicas = var.least
    selector { match_labels = { app = "web" } }
    template {
      metadata { labels = { app = "web" } }
      spec {
        container {
          name  = "web"
          image = "registry.example.com/web:1"
          resources {
            requests = { cpu = "500m", memory = "512Mi" }
            limits   = { cpu = "1", memory = "2Gi" }
          }
        }
      }
    }
  }
}
resource "kubernetes_horizontal_pod_autoscaler_v2" "web" {
  metadata {
    name      = "web"
    namespace = "shop"
  }
  spec {
    min_replicas = var.least
    max_replicas = var.most
    scale_target_ref {
      api_version = "apps/v1"
      kind        = "Deployment"
      name        = kubernetes_deployment.web.metadata[0].name
    }
    metric {
      type = "Resource"
      resource {
        name = "cpu"
        target {
          type                = "Utilization"
          average_utilization = 60
        }
      }
    }
  }
}
variable "least" { default = 1 }
variable "most" { default = 1 }
"""
    eight = "8 pods at the top, 2 again five minutes after"
    return [
        Scene("HPA, CPU, YAML", eight, _plain(code.deployment(), code.service(), code.hpa()),
              _at(), USUAL, PODS, (workload(),), reading=30),
        Scene("HPA, CPU, Helm with values-prod.yaml", eight, chart, _at(), USUAL, PODS,
              (workload(),), env="prod", reading=30),
        Scene("HPA, CPU, Kustomize overlay", eight, overlay, _at(), USUAL, PODS, (workload(),),
              env="prod", reading=30),
        Scene("HPA, CPU, Terraform with prod.tfvars", eight,
              {"infra/main.tf": terraform, "infra/prod.tfvars": "least = 2\nmost = 12\n"},
              _at(IN_TERRAFORM), USUAL, PODS, (workload(address=IN_TERRAFORM),), env="prod",
              reading=30),
    ]  # fmt: skip


def _metrics() -> list[Scene]:
    held = {"request": {"memory": "32MiB"},
            "steps": ({"do": "call", "to": "service.partner", "wait": "2s"},),
            "services": {"partner": {"kind": "api", "description": "A slow partner"}}}  # fmt: skip
    memory = PodMetric("memory", 60, 512)
    slow = {"wait": 2.0, "memory": 32.0}
    slower = {**slow, "work": 0.05}
    rate = ("{type: Pods, pods: {metric: {name: http_requests_per_second}, "
            "target: {type: AverageValue, averageValue: '3'}}}")  # fmt: skip
    both = f"{code.cpu_metric(80)}, {code.cpu_metric(60, 'memory')}"
    return [
        Scene(
            "HPA, memory, Helm",
            "2.05 s x 32 MiB a request: 24 a second hold 1,570 MiB, 6 pods at 307 each",
            code.helm({"web": code.deployment(), "hpa": code.hpa(
                code.cpu_metric("{{ .Values.memory }}", "memory"))}, "memory: 90\n",
                "memory: 60\n"),
            _at(work=0.05, **held), USUAL, PODS, (workload(memory, given=slower),), env="prod",
            reading=30,
        ),
        Scene(
            "HPA, CPU and memory, Kustomize", "CPU at 80% asks for 6, and so does memory",
            code.kustomize({"web": code.deployment(), "hpa": code.hpa(code.cpu_metric(80))},
                           code.hpa_patch({"/spec/metrics": f"[{both}]"})),
            _at(**held), USUAL, PODS,
            (workload(PodMetric("cpu", 80, 0.5), memory, given=slow),), env="prod", reading=30,
        ),
        Scene(
            "HPA, requests a second per pod", "3 a second each: 8 pods",
            _plain(code.deployment(), code.service(), code.hpa(rate)), _at(), USUAL, PODS,
            (workload(PodMetric("requests", 3.0)),), reading=30,
        ),
    ]  # fmt: skip


def _worker(kind: str, *, at: str) -> dict[str, Any]:
    """Return the definition of workers that take a message of one second at a time."""
    return {
        "version": 1,
        "drivers": {"rate": {"kind": "rate", "value": 1.2, "every": "second"}},
        "actions": {"go": {"rate": "drivers.rate", "runs_on": at, "request": {"steps": [
            {"do": "queue_message", "to": kind, "times": 0, "wait": "0ms"},
            {"do": "compute", "time": "1s"}]}}},
        "runtime": [{"target": at, "concurrency": 1, "ready_after": READY}],
        "clients": {"timeout": "10m", "waits": 0.5},
    }  # fmt: skip


def _queues() -> list[Scene]:
    at = "kubernetes.kubernetes_deployment.shop/worker"
    queue = {"infra/main.tf": 'provider "aws" { region = "ap-south-1" }\n'
             'resource "aws_sqs_queue" "jobs" { name = "shop-jobs" }\n'}  # fmt: skip
    body = code.deployment("worker", limit='"2"', cpu='"1"')
    outside = ("{type: External, external: {metric: {name: sqs_approximate_number_of_messages_"
               "visible, selector: {matchLabels: {queue_name: shop-jobs}}}, "
               "target: {type: AverageValue, averageValue: '10'}}}")  # fmt: skip
    trigger = """- type: aws-sqs-queue
      metadata:
        queueURL: https://sqs.ap-south-1.amazonaws.com/123456789012/shop-jobs
        queueLength: '10'
        awsRegion: ap-south-1"""
    # Twelve a second are more than ten workers do, so there is one way up and one way down.
    jobs = ((0.0, 1.0), (600.0, 1.0), (660.0, 10.0), (1500.0, 10.0), (1560.0, 1.0), (3600.0, 1.0))
    burst = ((0.0, 0.0), (900.0, 0.0), (901.0, 10.0), (1800.0, 10.0), (1801.0, 0.0), (3600.0, 0.0))

    def workers(least: int, *, flight: bool, zero: bool = False) -> Part:
        def scaler(fleet: Fleet, _slow: bool) -> Any:
            line = fleet.queue
            assert line is not None

            def messages() -> float:
                """KEDA counts messages being worked on as well, the plain metric does not."""
                return len(line.line) + (line.taken if flight else 0)

            hpa = PodAutoscaler(
                fleet, max(least, 1), 10, (PodMetric("queue", 10, outside=messages),)
            )
            return Keda(hpa, least, lambda: messages() > 0) if flight or zero else hpa  # fmt: skip

        return Part(at, partial(pods, count=least, work=1.0, queue=1), scaler)

    return [
        Scene(
            "HPA, length of an outside queue", "one pod for ten waiting messages",
            {**queue, **_plain(body, code.hpa(outside, name="worker", most=10))},
            _worker("aws_sqs_queue.jobs", at=at), 1.2, jobs, (workers(2, flight=False),),
            reading=60, timed=False,
        ),
        Scene(
            "KEDA, length of a queue, Helm", "one pod for ten messages, those in work included",
            {**queue, **code.helm(
                {"worker": body, "scale": code.scaled_object(
                    trigger, name="worker", least=2, most=10).replace(
                        "maxReplicaCount: 10", "maxReplicaCount: {{ .Values.most }}")},
                "most: 2\n", "most: 10\n")},
            _worker("aws_sqs_queue.jobs", at=at), 1.2, jobs, (workers(2, flight=True),),
            env="prod", reading=60, timed=False,
        ),
        Scene(
            "KEDA, from and to zero",
            "none until a message comes, none five minutes after the last",
            {**queue, **_plain(body.replace("replicas: 2", "replicas: 0"),
                               code.scaled_object(trigger, name="worker", least=0, most=10))},
            _worker("aws_sqs_queue.jobs", at=at), 1.2, burst,
            (workers(0, flight=True, zero=True),), reading=60, timed=False,
        ),
    ]  # fmt: skip


def _behaviours() -> list[Scene]:
    def helm(behavior: str) -> code.Files:
        return code.helm(
            {"web": code.deployment(), "service": code.service(),
             "hpa": code.hpa(behavior="{{ .Values.behavior | toJson }}")},
            "behavior: {}\n", f"behavior: {behavior}\n",
        )  # fmt: skip

    slow = "{scaleDown: {policies: [{type: Pods, value: 1, periodSeconds: 60}]}}"
    limited = "{policies: [{type: Pods, value: 2, periodSeconds: 60}]}"
    fixed = "{scaleDown: {selectPolicy: Disabled}}"
    return [
        Scene(
            "HPA behavior, one pod a minute down, Helm", "8 to 2 in six steps of a minute",
            helm(slow), _at(), USUAL, PODS,
            (workload(down=Behaviour((("Pods", 1, 60),), 300.0)),), env="prod", reading=30,
            runs=_MANY,
        ),
        Scene(
            "HPA behavior, two pods a minute up, Kustomize",
            "2, 4, 6 and 8, a minute apart",
            code.kustomize({"web": code.deployment(), "service": code.service(),
                            "hpa": code.hpa()},
                           code.hpa_patch({"/spec/behavior": f"{{scaleUp: {limited}}}"})),
            _at(), USUAL, PODS, (workload(up=Behaviour((("Pods", 2, 60),))),), env="prod",
            reading=30,
        ),
        Scene(
            "HPA behavior, never down", "8 pods until the end",
            _plain(code.deployment(), code.service(), code.hpa(behavior=fixed)), _at(), USUAL,
            PODS, (workload(down=Behaviour((("Percent", 100, 15),), 300.0, "Disabled")),),
            more=_never_removes, reading=30, runs=_MANY,
        ),
    ]  # fmt: skip


def _clock_and_nodes() -> list[Scene]:
    cron = """- type: cron
      metadata: {timezone: Etc/UTC, start: 30 7 * * *, end: 30 9 * * *, desiredReplicas: '6'}
    - type: cpu
      metricType: Utilization
      metadata: {value: '60'}"""
    hours = ((0.0, 1.0), (8 * HOUR, 1.0), (8 * HOUR + 120, 3.0), (9 * HOUR, 3.0),
             (9 * HOUR + 120, 1.0), (10.5 * HOUR, 1.0))  # fmt: skip

    def clock(fleet: Fleet, _slow: bool) -> PodAutoscaler:
        world = fleet.world

        def asks() -> float:
            return 6.0 if 7.5 * HOUR <= world.now < 9.5 * HOUR else 0.0

        cpu = PodMetric("cpu", 60, 0.5)
        return PodAutoscaler(fleet, 2, 12, (PodMetric("cron", 1.0, outside=asks), cpu))

    def on_nodes(most: int, starts: float, least: int = 1) -> Callable[[Fleet, bool], Any]:
        def scaler(fleet: Fleet, _slow: bool) -> PodAutoscaler:
            hpa = PodAutoscaler(fleet, 2, 12, (CPU,))
            nodes = NodeAutoscaler(fleet, least, 3, least, most, starts)
            begin = hpa.begin

            def with_nodes() -> None:
                nodes.begin()
                begin()

            hpa.begin = with_nodes  # type: ignore[method-assign]
            hpa.nodes = nodes  # type: ignore[attr-defined]
            return hpa

        return scaler

    nodes = "aws_eks_node_group.general"
    zone = "ap-south-1a"
    objects = _plain(code.deployment(), code.service(), code.hpa())
    longer = (*PODS[:-1], (4320.0, 1.0))

    def grows(most: int) -> dict[str, Any]:
        found = _at()
        found["runtime"].append({"target": nodes, "ready_after": 120})
        return {"files": {"infra/main.tf": code.eks({"general": (1, most, zone)}), **objects},
                "definition": found}  # fmt: skip

    spread = """topologySpreadConstraints:
        - maxSkew: 1
          topologyKey: topology.kubernetes.io/zone
          whenUnsatisfiable: DoNotSchedule
          labelSelector: {matchLabels: {app: web}}"""

    def skewed(fleet: Fleet, _slow: bool) -> PodAutoscaler:
        """Two nodes in one zone and one in the other, three pods each, at most one more in one."""
        room = {"a": 6, "b": 3}

        def place(machine: Machine) -> bool:
            here = {z: sum(m.zone == z and m.state in ("starting", "serving")
                           for m in fleet.machines) for z in room}  # fmt: skip
            fits = [z for z in room if here[z] < room[z] and here[z] - min(here.values()) < 1]
            if not fits:
                return False
            machine.zone = min(fits, key=lambda z: here[z])
            return True

        fleet.place = place
        return PodAutoscaler(fleet, 2, 12, (CPU,))

    first = "kubernetes.kubernetes_deployment.shop/web"
    fixed = {"infra/main.tf": code.eks({"left": (2, 2, "ap-south-1a"), "right": (1, 1,
                                                                                 "ap-south-1b")}),
             **_plain(code.deployment(more=spread), code.service(), code.hpa())}  # fmt: skip
    return [
        Scene(
            "KEDA, cron and CPU", "6 pods from 7:30 to 9:30, 2 otherwise",
            _plain(code.deployment(), code.service(), code.scaled_object(cron, least=2)),
            _at(usual=3.0), 3.0, hours, (Part(WEB, pods, clock),), reading=60, runs=2,
        ),
        Scene(
            "HPA with nodes that grow", "8 pods need 3 nodes; the new ones wait two minutes",
            grows(4)["files"], grows(4)["definition"], USUAL, longer,
            (Part(WEB, pods, on_nodes(4, 120.0), None, nodes, NODE),), reading=30,
            fixed=(CLUSTER, CLUSTER),
        ),
        Scene(
            "HPA with too few nodes", "2 nodes hold 6 pods; 2 wait for ever, and 6 are enough",
            grows(2)["files"], grows(2)["definition"], USUAL, longer,
            (Part(WEB, pods, on_nodes(2, 120.0), None, nodes, NODE),), reading=30,
            fixed=(CLUSTER, CLUSTER),
        ),
        Scene(
            "Pods spread over two zones", "4 + 3 pods fit with a skew of one, of the 8 wanted",
            fixed, _at(), USUAL, PODS,
            (Part(first, partial(pods, zones=("a", "b")), skewed),), reading=30,
        ),
    ]  # fmt: skip


def scenes() -> list[Scene]:
    """Return every scene with pods."""
    return [*_formats(), *_metrics(), *_queues(), *_behaviours(), *_clock_and_nodes()]
