"""Which files are Kubernetes, and which directory is a root of its own."""

from __future__ import annotations

from pathlib import Path

import pytest

from stackweight.ingest.inventory import detect_stack

WEB = "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: web\n"
API = WEB.replace("web", "api")


def tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def roots(path: Path) -> list[str]:
    return [p.as_posix() for p in detect_stack(path).roots.get("kubernetes", [])]


def test_manifests_of_one_application_are_one_root(tmp_path: Path) -> None:
    tree(tmp_path, {"deploy/web/app.yaml": WEB, "deploy/api/app.yml": API, "README.md": "x"})
    assert roots(tmp_path) == ["deploy"]


def test_same_objects_twice_split_into_environments(tmp_path: Path) -> None:
    tree(tmp_path, {"k8s/dev/web.yaml": WEB, "k8s/prod/web.yaml": WEB, "k8s/prod/api.yaml": API})
    assert roots(tmp_path) == ["k8s/dev", "k8s/prod"]


def test_json_manifest(tmp_path: Path) -> None:
    tree(tmp_path, {"web.json": '{\n "apiVersion": "v1",\n "kind": "Pod", "metadata": {}}'})
    assert roots(tmp_path) == ["."]


@pytest.mark.parametrize(
    "text",
    [
        '---\n{"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "a"}}\n',
        '# made by a tool\n--- # first\n\n{\n  "apiVersion": "v1",\n  "kind": "Pod"\n}\n---\n',
        "{apiVersion: apps/v1, kind: Deployment, metadata: {name: web}}\n",
        '"apiVersion": v1\n"kind": Pod\n"metadata": {"name": "a"}\n',
    ],
)
def test_json_in_a_yaml_file(tmp_path: Path, text: str) -> None:
    tree(tmp_path, {"web.yaml": text})
    assert roots(tmp_path) == ["."]


@pytest.mark.parametrize(
    "text",
    [
        '{"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "web"}}',
        "apiVersion: v1\nkind: List\nitems:\n- apiVersion: v1\n  kind: Pod\n"
        "  metadata: {name: a}\n",
    ],
)
def test_same_objects_twice_in_json_or_a_list(tmp_path: Path, text: str) -> None:
    tree(tmp_path, {"k8s/dev/all.yaml": text, "k8s/prod/all.yaml": text})
    assert roots(tmp_path) == ["k8s/dev", "k8s/prod"]


def test_overlays_are_roots_and_their_base_is_not(tmp_path: Path) -> None:
    head = "apiVersion: kustomize.config.k8s.io/v1beta1\nkind: Kustomization\n"
    tree(
        tmp_path,
        {
            "base/kustomization.yaml": "resources: [web.yaml]\n",
            "base/web.yaml": WEB,
            "parts/debug/kustomization.yaml": "kind: Component\npatches: []\n",
            "overlays/dev/kustomization.yaml": head + "resources: [../../base]\n",
            "overlays/prod/kustomization.yml": head
            + "resources: [../../base, api.yaml]\npatches: [{path: size.yaml}]\n",
            "overlays/prod/api.yaml": API,
            "overlays/prod/size.yaml": WEB,
        },
    )
    assert roots(tmp_path) == ["overlays/dev", "overlays/prod"]


def test_overlays_in_a_circle_stay_visible(tmp_path: Path) -> None:
    tree(
        tmp_path,
        {
            "a/kustomization.yaml": "resources: [../b]\n",
            "b/kustomization.yaml": "resources: [../a]\n",
        },
    )
    assert roots(tmp_path) == ["a", "b"]


def test_charts_own_their_files(tmp_path: Path) -> None:
    tree(
        tmp_path,
        {
            "chart/Chart.yaml": "apiVersion: v2\nname: web\nversion: 1.0.0\n",
            "chart/values.yaml": "replicas: 2\n",
            "chart/crds/x.yaml": WEB,
            "chart/templates/web.yaml": WEB + "spec: {{ .Values.replicas }}\n",
            "chart/charts/db/Chart.yaml": "apiVersion: v2\nname: db\nversion: 1.0.0\n",
            "chart/charts/db/templates/db.yaml": API,
            "library/Chart.yaml": "apiVersion: v2\nname: common\ntype: library\nversion: 1.0.0\n",
            "library/templates/_helpers.yaml": WEB,
        },
    )
    assert roots(tmp_path) == ["chart"]


def test_other_yaml_is_not_kubernetes(tmp_path: Path) -> None:
    tree(
        tmp_path,
        {
            "compose.yaml": "services:\n  web:\n    image: nginx\n",
            ".github/workflows/ci.yml": "on: push\njobs: {}\n",
            "stack.yaml": "AWSTemplateFormatVersion: '2010-09-09'\nResources: {}\n",
            "kind.yaml": "kind: Cluster\napiVersion: kind.x-k8s.io/v1alpha4\n",
            "skaffold.yaml": "apiVersion: skaffold/v4beta11\nkind: Config\n",
            "openapi.json": '{"openapi": "3.1.0", "kind": 1}',
            "roles/app/templates/web.yaml": WEB + "spec:\n  replicas: {{ replicas }}\n",
            "values.yaml": "apiVersion: 1\n",
            "nested.yaml": "a:\n  apiVersion: v1\n  kind: Pod\n",
        },
    )
    assert roots(tmp_path) == []


def test_kubernetes_beside_terraform_and_ansible(tmp_path: Path) -> None:
    tree(
        tmp_path,
        {
            "infra/main.tf": 'resource "aws_eks_cluster" "shop" {}\n',
            "k8s/web.yaml": WEB,
            "site.yml": "- hosts: all\n  tasks:\n    - ansible.builtin.ping:\n",
        },
    )
    found = detect_stack(tmp_path)
    assert set(found.roots) == {"terraform", "ansible", "kubernetes"}
    assert found.roots["kubernetes"] == [Path("k8s")]
