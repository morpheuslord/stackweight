"""Manifests to resources, edges and unknowns.

Regenerate the golden with ``pytest --update-golden`` and review every changed line against
the manifests.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from stackweight.models.graph import EdgeKind
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.kubernetes.parser import KubernetesParser
from stackweight.parsers.registry import parse_stack

FIX = Path(__file__).parents[2] / "fixtures" / "stacks" / "kubernetes"
SHOP = FIX / "shop" / "manifests"
GOLDEN = FIX / "shop" / "expected.parsed.json"
FIXED = datetime(2026, 12, 1, tzinfo=UTC)


def parse(root: Path) -> ParsedStack:
    return KubernetesParser(clock=lambda: FIXED).parse(root, ParseOptions())


def text(tmp_path: Path, manifest: str) -> ParsedStack:
    (tmp_path / "m.yaml").write_text(manifest)
    return parse(tmp_path)


def edges(stack: ParsedStack) -> set[tuple[str, str, str]]:
    def short(address: str) -> str:
        return address.partition("kubernetes_")[2]

    return {(short(e.source), short(e.target), e.kind.value) for e in stack.edges}


def test_golden(request: pytest.FixtureRequest) -> None:
    dumped = parse(SHOP).model_copy(update={"tool_version": "test"}).model_dump_json(indent=2)
    if request.config.getoption("--update-golden"):
        GOLDEN.write_text(dumped + "\n")
    assert dumped + "\n" == GOLDEN.read_text()


def test_what_pods_ask_for() -> None:
    stack = parse(SHOP)

    def asked(address: str) -> tuple[object, object]:
        found = stack.resource(address).attributes
        return found["pod_cpu_request"].value, found["pod_memory_request_gib"].value

    assert asked("kubernetes_deployment.shop/web") == (0.25, 0.25)
    # Its migration container asks for a whole core before the others start.
    assert asked("kubernetes_deployment.shop/checkout") == (1.0, 0.5)
    # It asks for nothing itself; the namespace's LimitRange answers for it.
    assert asked("kubernetes_deployment.shop/cart") == (0.1, 0.125)


def test_a_limit_range_fills_in_what_it_does_not_say(tmp_path: Path) -> None:
    """The largest amount allowed is the default limit, and that or the smallest the request."""
    stack = text(
        tmp_path,
        """
apiVersion: v1
kind: LimitRange
metadata: {name: bounds}
spec: {limits: [{type: Container, max: {memory: 2Gi}, min: {cpu: 50m, memory: 64Mi}}]}
---
apiVersion: v1
kind: Pod
metadata: {name: web}
spec: {containers: [{name: web, image: web}]}
""",
    )
    found = stack.resource("kubernetes_pod.default/web").attributes
    assert found["pod_cpu_request"].value == 0.05
    assert "pod_cpu_limit" not in found
    assert found["pod_memory_request_gib"].value == found["pod_memory_limit_gib"].value == 2


def test_ports_on_the_network_of_the_node_are_taken_once(tmp_path: Path) -> None:
    pod = """
apiVersion: v1
kind: Pod
metadata: {name: %s}
spec: {hostNetwork: %s, containers: [{name: web, image: web, ports: [{containerPort: 80}]}]}
"""
    stack = text(tmp_path, pod % ("node", "true") + "---" + pod % ("own", "false"))
    assert stack.resource("kubernetes_pod.default/node").attributes["one_per_node"].value is True
    assert "one_per_node" not in stack.resource("kubernetes_pod.default/own").attributes


def test_who_calls_whom() -> None:
    found = edges(parse(SHOP))
    for source, target in (
        ("ingress.shop/web", "service.shop/web"),
        ("service.shop/web", "deployment.shop/web"),
        ("deployment.shop/web", "service.shop/catalogue"),
        ("deployment.shop/web", "service.shop/cart"),
        ("deployment.shop/cart", "service.shop/sessions"),
        ("horizontal_pod_autoscaler.shop/web", "deployment.shop/web"),
        ("cron_job.shop/nightly-export", "persistent_volume_claim.shop/exports"),
    ):
        assert any((s, t) == (source, target) for s, t, _ in found), (source, target)


def test_secret_values_are_never_kept() -> None:
    assert "hunter2" not in parse(SHOP).model_dump_json()


def test_other_kinds_are_counted_or_left_out() -> None:
    stack = parse(SHOP)
    types = {r.type for r in stack.resources}
    assert "kubernetes_custom_resource" in types
    messages = [w.message for w in stack.warnings]
    assert any("Kafka" in m for m in messages)
    assert not any("Certificate" in m or "ServiceMonitor" in m for m in messages)


def test_later_declaration_wins(tmp_path: Path) -> None:
    one = (
        "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: web}\n"
        "spec: {replicas: %d, template: {spec: {containers: [{name: a, image: b}]}}}\n"
    )
    stack = text(tmp_path, one % 1 + "---\n" + one % 5)
    assert stack.resource("kubernetes_deployment.default/web").attributes["replicas"].value == 5
    assert "kubernetes_replaced" in {w.code for w in stack.warnings}
    assert "kubernetes_no_request" in {w.code for w in stack.warnings}


def test_expressions_and_wrong_types_become_unknown(tmp_path: Path) -> None:
    stack = text(
        tmp_path,
        "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: web}\n"
        "spec:\n  replicas: many\n  template:\n    spec:\n      containers:\n"
        "      - {name: a, resources: {requests: {cpu: lots, memory: 1Gi}}}\n",
    )
    holes = {u.attribute for u in stack.unknowns}
    assert {"replicas", "pod_cpu_request"} <= holes


def test_services_find_pods_by_label_in_their_namespace(tmp_path: Path) -> None:
    pod = (
        "apiVersion: v1\nkind: Pod\nmetadata: {name: %s, namespace: %s, labels: {app: %s}}\n"
        "spec: {containers: [{name: a, image: b}]}\n---\n"
    )
    service = "apiVersion: v1\nkind: Service\nmetadata: {name: s, namespace: one}\nspec: %s\n"
    pods = pod % ("a", "one", "x") + pod % ("b", "two", "x") + pod % ("c", "one", "y")
    found = edges(text(tmp_path, pods + service % "{selector: {app: x}}"))
    assert {t for s, t, _ in found if s == "service.one/s"} == {"pod.one/a"}
    without = edges(text(tmp_path, pods + service % "{ports: [{port: 1}]}"))
    assert not {t for s, t, _ in without if s == "service.one/s"}


def test_edges_have_kinds_the_load_can_follow() -> None:
    kinds = {e.kind for e in parse(SHOP).edges}
    assert kinds <= set(EdgeKind)


@pytest.mark.no_cover
def test_five_thousand_objects_in_a_few_seconds(tmp_path: Path) -> None:
    one = (
        "apiVersion: apps/v1\nkind: Deployment\nmetadata: {{name: w{0}, namespace: n{1}}}\n"
        "spec:\n  replicas: 2\n  selector: {{matchLabels: {{app: w{0}}}}}\n  template:\n"
        "    metadata: {{labels: {{app: w{0}}}}}\n    spec:\n      containers:\n"
        "      - name: a\n        image: x:1\n        env:\n"
        "        - {{name: NEXT, value: 'http://w{2}.n{1}.svc.cluster.local:80'}}\n"
        "        resources: {{requests: {{cpu: 100m, memory: 128Mi}}}}\n---\n"
        "apiVersion: v1\nkind: Service\nmetadata: {{name: w{0}, namespace: n{1}}}\n"
        "spec: {{selector: {{app: w{0}}}, ports: [{{port: 80}}]}}\n---\n"
    )
    parts = [one.format(i, i % 5, (i + 5) % 2500) for i in range(2500)]
    (tmp_path / "all.yaml").write_text("".join(parts))
    start = time.process_time()
    stack = parse(tmp_path)
    assert time.process_time() - start < 8
    assert len(stack.resources) == 5000
    assert len(stack.edges) == 5000


def test_copies_of_one_application_are_pointed_out(tmp_path: Path) -> None:
    one = (
        "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: web}\n"
        "spec: {template: {spec: {containers: [{name: a, image: b}]}}}\n"
    )
    for place in ("release/all.yaml", "chart/templates/web.yaml"):
        (tmp_path / place).parent.mkdir(parents=True)
        (tmp_path / place).write_text(one)
    (tmp_path / "chart" / "Chart.yaml").write_text("apiVersion: v2\nname: w\nversion: 1.0.0\n")
    stack = parse_stack(tmp_path, ParseOptions())
    (warning,) = [w for w in stack.warnings if w.code == "kubernetes_same_workloads"]
    assert warning.message.startswith("chart, release declare the same workloads")


def test_values_files_outside_an_upload_are_refused(tmp_path: Path) -> None:
    (tmp_path / "secret.yaml").write_text("name: outside\n")
    chart = tmp_path / "stack"
    (chart / "templates").mkdir(parents=True)
    (chart / "Chart.yaml").write_text("apiVersion: v2\nname: w\nversion: 1.0.0\n")
    (chart / "templates" / "p.yaml").write_text(
        "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: '{{ .Values.name | default `no` }}'}\n"
    )
    options = ParseOptions(var_files=[tmp_path / "secret.yaml"])
    stack = parse_stack(chart, options)
    assert "var_file_outside_stack" in {w.code for w in stack.warnings}
    assert [r.name for r in stack.resources] == ["no"]
    named = parse_stack(chart, options, allow_external_var_files=True)
    assert [r.name for r in named.resources] == ["outside"]
