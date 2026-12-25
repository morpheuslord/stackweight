"""A definition names the Ingress or Service people know; the load goes to what answers it."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.kubernetes import SHOP, graph
from support.resources import code

from stackweight.benchmarks.model import CapacityFigure
from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.kubernetes.choice import ClusterChoice
from stackweight.kubernetes.limits import PodLimits
from stackweight.load.operations import Dimension
from stackweight.load.schema import SelectorDef
from stackweight.load.targets import resolve_target
from stackweight.models.resource import Resource
from stackweight.models.values import Unknown

K = "kubernetes.kubernetes_"
WORKLOAD = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: %(name)s, namespace: %(space)s}
spec:
  selector: {matchLabels: {app: %(name)s}}
  template:
    metadata: {labels: {app: %(name)s}}
    spec: {containers: [{name: main, image: registry.example.com/%(name)s:1}]}
---
apiVersion: v1
kind: Service
metadata: {name: %(name)s, namespace: %(space)s}
spec: {type: %(type)s, selector: {app: %(name)s}, ports: [{port: 80}]}
---
"""
INGRESS = """
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata: {name: site, namespace: web, annotations: %(notes)s}
spec:
  ingressClassName: %(name)s
  defaultBackend: {service: {name: site, port: {number: 80}}}
---
"""


def build(tmp_path: Path, text: str, cloud: str) -> dict[str, Resource]:
    (tmp_path / "all.yaml").write_text(text, encoding="utf-8")
    place = {
        "aws": ("ap-south-1", "m7i.large"),
        "azure": ("eastus", "Standard_D2s_v5"),
        "gcp": ("us-central1", "e2-standard-2"),
    }[cloud]
    choice = ClusterChoice(cloud=cloud, region=place[0], node_type=place[1])  # type: ignore[arg-type]
    return dict(graph(tmp_path, choice).resources)


def test_a_service_stands_for_the_workloads_it_selects() -> None:
    found = resolve_target(f"{K}service.shop/catalogue", graph(SHOP).resources)
    assert found == [f"{K}deployment.shop/catalogue"]


def test_an_ingress_stands_for_its_load_balancer() -> None:
    found = resolve_target(f"{K}ingress.shop/web", graph(SHOP).resources)
    assert found == [f"{K}ingress.shop/web#load_balancer"]


def test_selectors_and_patterns_are_followed_too() -> None:
    resources = graph(SHOP).resources
    by_type = resolve_target(SelectorDef(type="kubernetes_ingress"), resources)
    assert by_type == [f"{K}ingress.shop/web#load_balancer"]
    everything = resolve_target(f"{K}service.*", resources)
    assert f"{K}deployment.shop/web" in everything
    assert not any(a.startswith(f"{K}service.") for a in everything)


@pytest.mark.parametrize(
    ("cloud", "answers"),
    [
        ("aws", f"{K}service.ingress-nginx/ingress-nginx-controller#load_balancer"),
        ("gcp", f"{K}service.ingress-nginx/ingress-nginx-controller#load_balancer"),
        ("azure", f"{K}cluster.cluster#nodes#load_balancer"),
    ],
)
def test_an_ingress_of_a_controller_in_the_stack_uses_that_controllers_balancer(
    tmp_path: Path, cloud: str, answers: str
) -> None:
    controller = {
        "name": "ingress-nginx-controller",
        "space": "ingress-nginx",
        "type": "LoadBalancer",
    }
    site = {"name": "site", "space": "web", "type": "ClusterIP"}
    text = WORKLOAD % controller + WORKLOAD % site + INGRESS % {"name": "nginx", "notes": "{}"}
    resources = build(tmp_path, text, cloud)
    assert resolve_target(f"{K}ingress.web/site", resources) == [answers]


def test_ingresses_of_one_group_share_its_balancer(tmp_path: Path) -> None:
    notes = "{alb.ingress.kubernetes.io/group.name: shared}"
    one = INGRESS % {"name": "alb", "notes": notes}
    resources = build(tmp_path, one.replace("site,", "a,") + one.replace("site,", "b,"), "aws")
    assert resolve_target(f"{K}ingress.web/b", resources) == [f"{K}ingress.web/a#load_balancer"]


def test_an_entry_with_nothing_behind_it_stays_itself(tmp_path: Path) -> None:
    text = INGRESS % {"name": "somebody-elses", "notes": "{}"}
    resources = build(tmp_path, text, "aws")
    assert resolve_target(f"{K}ingress.web/site", resources) == [f"{K}ingress.web/site"]


def workload(type_: str = "kubernetes_deployment", **attributes: object) -> Resource:
    return Resource(
        address=f"kubernetes.{type_}.x/y",
        provider="kubernetes",
        type=type_,
        name="y",
        attributes={n: code(v) for n, v in attributes.items()},  # type: ignore[arg-type]
    )


def limit(resource: Resource, dimension: Dimension) -> CapacityFigure | Unknown:
    return PodLimits(LibraryBenchmarks([])).lookup(resource, dimension, None)


def test_pods_together_may_use_their_limits_at_the_most_pods() -> None:
    scaled = workload(
        replicas=2, scaled_by="hpa", max_replicas=8, pod_cpu_limit=0.5, pod_memory_limit_gib=1
    )
    cpu, memory = limit(scaled, Dimension.CPU_MS_PER_S), limit(scaled, Dimension.MEMORY_MB)
    assert isinstance(cpu, CapacityFigure)
    assert isinstance(memory, CapacityFigure)
    assert (cpu.value, cpu.unit, cpu.scope) == (4000.0, "ms/s", "8 pods")
    assert memory.value == pytest.approx(8 * 1073.741824)
    one = limit(workload(pod_cpu_limit=2), Dimension.CPU_MS_PER_S)
    assert isinstance(one, CapacityFigure)
    assert one.value == 2000.0


@pytest.mark.parametrize(
    ("resource", "why"),
    [
        (workload(), "no CPU limit; see the CPU use of its nodes"),
        (workload(pod_cpu_limit=1, replicas=0), "it runs no pods"),
        (workload(pod_cpu_limit=1, scaled_by="hpa"), "max_replicas is not known"),
        (workload("kubernetes_daemonset", pod_cpu_limit=1), "one pod on each node"),
        (workload("kubernetes_cron_job", pod_cpu_limit=1), "at its own speed"),
    ],
)
def test_without_a_limit_the_reason_says_why(resource: Resource, why: str) -> None:
    found = limit(resource, Dimension.CPU_MS_PER_S)
    assert isinstance(found, Unknown)
    assert why in found.reason_text()
