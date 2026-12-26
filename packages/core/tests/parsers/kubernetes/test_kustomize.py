"""Overlays: what is merged, renamed and generated, and what is left out with a reason."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from stackweight.ingest.inventory import walk_files
from stackweight.ingest.tree import Tree
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.kubernetes.kustomize import build_overlay
from stackweight.parsers.kubernetes.objects import ObjectSet
from stackweight.parsers.registry import parse_stack

WEB = """\
apiVersion: apps/v1
kind: Deployment
metadata: {name: web}
spec:
  replicas: 1
  selector: {matchLabels: {app: web}}
  template:
    metadata: {labels: {app: web}}
    spec:
      containers:
        - name: web
          image: registry.example.com/web:1.0
          env: [{name: MODE, value: dev}, {name: API, value: "http://api"}]
          envFrom: [{configMapRef: {name: settings}}]
          resources: {requests: {cpu: 100m, memory: 128Mi}}
        - {name: proxy, image: "envoy:1.30"}
---
apiVersion: v1
kind: Service
metadata: {name: web}
spec: {selector: {app: web}, ports: [{port: 80}]}
"""


def build(tmp_path: Path, files: dict[str, str], root: str = "over") -> ObjectSet:
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    tree = Tree(tmp_path)
    for _, found in walk_files(tmp_path):
        tree.add(found)
    return build_overlay(tree, Path(root))


def one(found: ObjectSet, kind: str) -> dict[str, Any]:
    (item,) = [o for o in found.objects if o.kind == kind]
    return item.data


BASE = {
    "base/kustomization.yaml": (
        "resources: [web.yaml]\nconfigMapGenerator:\n- name: settings\n  literals: [LOG=info]\n"
    ),
    "base/web.yaml": WEB,
}


def test_strategic_merge_uses_the_apis_merge_keys(tmp_path: Path) -> None:
    patch = """\
apiVersion: apps/v1
kind: Deployment
metadata: {name: web}
spec:
  replicas: 4
  template:
    spec:
      containers:
        - name: web
          env: [{name: MODE, value: prod}]
          resources: {requests: {cpu: "1"}, limits: {memory: 1Gi}}
        - {name: proxy, $patch: delete}
        - {name: agent, image: "agent:2"}
"""
    found = build(
        tmp_path,
        BASE
        | {
            "over/kustomization.yaml": "resources: [../base]\npatches: [{path: size.yaml}]\n",
            "over/size.yaml": patch,
        },
    )
    assert found.warnings == []
    spec = one(found, "Deployment")["spec"]
    pods = {c["name"]: c for c in spec["template"]["spec"]["containers"]}
    assert spec["replicas"] == 4
    assert set(pods) == {"web", "agent"}
    assert {e["name"]: e["value"] for e in pods["web"]["env"]} == {
        "MODE": "prod",
        "API": "http://api",
    }
    assert pods["web"]["resources"] == {
        "requests": {"cpu": "1", "memory": "128Mi"},
        "limits": {"memory": "1Gi"},
    }


def test_json_patch_with_a_pattern_target(tmp_path: Path) -> None:
    over = """\
resources: [../base]
patches:
  - target: {kind: Deployment, name: "w.*", labelSelector: "app=web"}
    patch: |-
      - {op: replace, path: /spec/replicas, value: 9}
      - {op: remove, path: /spec/template/spec/containers/1}
  - target: {kind: Deployment}
    patch: |-
      - {op: add, path: /spec/template/spec/nodeSelector, value: {pool: web}}
      - {op: replace, path: /spec/nothing/here, value: 1}
"""
    base = BASE | {"base/web.yaml": WEB.replace("{name: web}\nspec:\n  rep", WEB_LABELS)}
    found = build(tmp_path, base | {"over/kustomization.yaml": over})
    spec = one(found, "Deployment")["spec"]
    assert spec["replicas"] == 9
    assert [c["name"] for c in spec["template"]["spec"]["containers"]] == ["web"]
    assert spec["template"]["spec"]["nodeSelector"] == {"pool": "web"}
    (warning,) = found.warnings
    assert "Deployment web" in warning.message
    assert warning.origin is not None and warning.origin.file == "over/kustomization.yaml"


def test_one_port_of_a_service_is_deleted(tmp_path: Path) -> None:
    """Ports of a Service go by ``port``, not by the ``containerPort`` of a container."""
    base = BASE | {
        "base/web.yaml": WEB.replace("ports: [{port: 80}]", "ports: [{port: 80}, {port: 443}]")
    }
    over = """\
resources: [../base]
patches:
  - patch: |-
      apiVersion: v1
      kind: Service
      metadata: {name: web}
      spec: {ports: [{port: 443, $patch: delete}]}
"""
    found = build(tmp_path, base | {"over/kustomization.yaml": over})
    assert one(found, "Service")["spec"]["ports"] == [{"port": 80}]


def test_a_pattern_target_picks_several_kinds(tmp_path: Path) -> None:
    over = """\
resources: [../base]
patches:
  - target: {kind: Deployment|StatefulSet}
    patch: "[{op: replace, path: /spec/replicas, value: 9}]"
  - target: {group: "ap+s", version: v1, kind: Deploy}
    patch: "[{op: replace, path: /spec/replicas, value: 1}]"
"""
    found = build(tmp_path, BASE | {"over/kustomization.yaml": over})
    assert one(found, "Deployment")["spec"]["replicas"] == 9
    (warning,) = found.warnings
    assert "fits nothing here: Deploy" in warning.message


WEB_LABELS = "{name: web, labels: {app: web}}\nspec:\n  rep"


def test_names_namespace_labels_images_and_replicas(tmp_path: Path) -> None:
    over = """\
namespace: shop
namePrefix: eu-
nameSuffix: -v2
labels: [{pairs: {team: store}, includeSelectors: true}]
images:
  - {name: registry.example.com/web, newName: mirror.example.com/web, newTag: "2.1"}
  - {name: envoy, digest: "sha256:abc"}
replicas: [{name: web, count: 6}]
resources: [../base]
"""
    found = build(tmp_path, BASE | {"over/kustomization.yaml": over})
    web = one(found, "Deployment")
    assert (web["metadata"]["name"], web["metadata"]["namespace"]) == ("eu-web-v2", "shop")
    assert web["spec"]["replicas"] == 6
    pod = web["spec"]["template"]["spec"]
    assert [c["image"] for c in pod["containers"]] == [
        "mirror.example.com/web:2.1",
        "envoy@sha256:abc",
    ]
    assert pod["containers"][0]["envFrom"] == [{"configMapRef": {"name": "eu-settings-v2"}}]
    assert one(found, "Service")["spec"]["selector"] == {"app": "web", "team": "store"}
    assert one(found, "ConfigMap")["metadata"]["name"] == "eu-settings-v2"


def test_generators_merge_and_secrets_keep_only_names(tmp_path: Path) -> None:
    over = """\
resources: [../base]
configMapGenerator:
  - {name: settings, behavior: merge, literals: [LOG=debug, "NAME='x'"], envs: [a.env]}
secretGenerator:
  - {name: keys, literals: [token=tiger-9], files: [tls.key]}
"""
    files = {
        "over/kustomization.yaml": over,
        "over/a.env": "# c\nREGION=in\n",
        "over/tls.key": "T9",
    }
    found = build(tmp_path, BASE | files)
    assert one(found, "ConfigMap")["data"] == {"LOG": "debug", "NAME": "x", "REGION": "in"}
    assert one(found, "Secret")["data"] == {"token": "", "tls.key": ""}


def test_components_change_what_the_overlay_collected(tmp_path: Path) -> None:
    files = {
        "over/kustomization.yaml": "resources: [../base]\ncomponents: [../ha]\n",
        "ha/kustomization.yaml": (
            "apiVersion: kustomize.config.k8s.io/v1alpha1\nkind: Component\n"
            "replicas: [{name: web, count: 3}]\nresources: [pdb.yaml]\n"
        ),
        "ha/pdb.yaml": (
            "apiVersion: policy/v1\nkind: PodDisruptionBudget\nmetadata: {name: web}\n"
            "spec: {minAvailable: 2, selector: {matchLabels: {app: web}}}\n"
        ),
    }
    found = build(tmp_path, BASE | files)
    assert one(found, "Deployment")["spec"]["replicas"] == 3
    assert one(found, "PodDisruptionBudget")


def test_replacements_and_vars(tmp_path: Path) -> None:
    over = """\
resources: [../base]
namePrefix: x-
replacements:
  - source: {kind: Service, name: web, fieldPath: metadata.name}
    targets:
      - select: {kind: Deployment}
        fieldPaths: ["spec.template.spec.containers.[name=web].env.[name=API].value"]
        options: {delimiter: "/", index: 2}
vars:
  - {name: MODE_FROM, objref: {kind: Deployment, name: web, apiVersion: apps/v1},
     fieldref: {fieldpath: "spec.template.spec.containers[0].env[0].name"}}
configMapGenerator: [{name: vars, literals: ["M=$(MODE_FROM)-$(OTHER)"]}]
"""
    found = build(tmp_path, BASE | {"over/kustomization.yaml": over})
    env = one(found, "Deployment")["spec"]["template"]["spec"]["containers"][0]["env"]
    assert env[1]["value"] == "http://x-web"
    maps = {o.name: o.data["data"] for o in found.objects if o.kind == "ConfigMap"}
    assert maps["x-vars"] == {"M": "MODE-$(OTHER)"}


def test_a_replacement_keeps_the_kind_of_value_it_replaces(tmp_path: Path) -> None:
    """A ConfigMap holds texts: "3" replicas become 3, and a number in an env becomes a text."""
    over = """\
resources: [../base]
configMapGenerator: [{name: sizes, literals: [count=3, cpu=250m, port=80]}]
replacements:
  - source: {kind: ConfigMap, name: sizes, fieldPath: data.count}
    targets:
      - {select: {kind: Deploy.*}, fieldPaths: [spec.replicas]}
      - {select: {kind: Deployment}, fieldPaths: [spec.paused], options: {create: true}}
  - source: {kind: Service, name: web, fieldPath: "spec.ports.[port=80].port"}
    targets:
      - select: {kind: Deployment}
        fieldPaths: ["spec.template.spec.containers.[name=web].env.[name=MODE].value"]
"""
    found = build(tmp_path, BASE | {"over/kustomization.yaml": over})
    spec = one(found, "Deployment")["spec"]
    assert (spec["replicas"], spec["paused"]) == (3, 3)
    assert spec["template"]["spec"]["containers"][0]["env"][0]["value"] == "80"


def test_bases_that_are_not_here_are_named_and_the_rest_is_built(tmp_path: Path) -> None:
    over = """\
resources:
  - ../base
  - https://github.com/example/metrics//deploy?ref=v1
  - github.com/example/agent
  - ../../outside
  - missing.yaml
"""
    found = build(tmp_path, BASE | {"over/kustomization.yaml": over})
    assert len(found.objects) == 3
    messages = " | ".join(w.message for w in found.warnings)
    for name in ("example/metrics", "example/agent", "../../outside", "missing.yaml"):
        assert name in messages
    assert "not fetched" in messages


@pytest.mark.parametrize(
    "files",
    [
        {"over/kustomization.yaml": "resources: [../over]\n"},
        {
            "over/kustomization.yaml": "resources: [../two]\n",
            "two/kustomization.yaml": "resources: [../over]\n",
        },
        {"over/kustomization.yaml": "components: [../over]\n"},
        {"over/kustomization.yaml": "resources: 3\npatches: {a: 1}\nimages: [1]\nvars: [2]\n"},
        {"over/kustomization.yaml": "[1, 2"},
        {"over/kustomization.yaml": "patches: [{target: {name: '(a+)+$'}, patch: '{a: 1}'}]\n"},
        {"over/kustomization.yaml": "replacements: [{source: {kind: X}}, 4, {path: no.yaml}]\n"},
        {"over/kustomization.yaml": "configMapGenerator: [{files: [../../../etc/passwd]}, 1]\n"},
    ],
)
def test_hostile_overlays_end(tmp_path: Path, files: dict[str, str]) -> None:
    build(tmp_path, files)


@pytest.mark.no_cover
def test_diamonds_of_bases_stay_bounded(tmp_path: Path) -> None:
    files = {"b0/kustomization.yaml": "resources: [web.yaml]\n", "b0/web.yaml": WEB}
    for i in range(1, 30):
        files[f"b{i}/kustomization.yaml"] = f"resources: [../b{i - 1}, ../b{i - 1}]\n"
    start = time.process_time()
    found = build(tmp_path, files, "b29")
    assert time.process_time() - start < 20
    assert any("nested too deeply" in w.message or "more than" in w.message for w in found.warnings)


def test_each_overlay_is_a_root_with_its_own_addresses(tmp_path: Path) -> None:
    build(
        tmp_path,
        BASE
        | {
            "env/dev/kustomization.yaml": "resources: [../../base]\n",
            "env/prod/kustomization.yaml": (
                "resources: [../../base]\nreplicas: [{name: web, count: 5}]\n"
            ),
        },
    )
    stack = parse_stack(tmp_path, ParseOptions())
    counts = {
        r.address: r.attributes["replicas"].value
        for r in stack.resources
        if r.type == "kubernetes_deployment"
    }
    assert counts == {
        "kubernetes.env/dev:kubernetes_deployment.default/web": 1,
        "kubernetes.env/prod:kubernetes_deployment.default/web": 5,
    }
    web = stack.resource("kubernetes.env/prod:kubernetes_deployment.default/web")
    assert web.source_ref is not None and web.source_ref.file == "base/web.yaml"


def test_a_wrong_kind_of_value_in_an_overlay(tmp_path: Path) -> None:
    app = """\
apiVersion: apps/v1
kind: StatefulSet
metadata: {name: db}
spec:
  template: {spec: {containers: [{name: {a: 5}, image: db}]}}
  volumeClaimTemplates: [{metadata: {name: d}, spec: {accessModes: 1.5}}]
"""
    patch = """\
apiVersion: apps/v1
kind: StatefulSet
metadata: {name: db}
spec: {template: {spec: {containers: [{name: x, image: new, $patch: {a: 5}}]}}}
"""
    root = """\
resources: [app.yaml]
patches: [{path: p.yaml}]
helmCharts: 5
replacements: [{source: {kind: StatefulSet}, targets: 5}]
"""
    files = {"over/kustomization.yaml": root, "over/app.yaml": app, "over/p.yaml": patch}
    template = one(build(tmp_path, files), "StatefulSet")["spec"]["template"]
    assert template["spec"]["containers"][0]["image"] == "new"
    assert [r.type for r in parse_stack(tmp_path, ParseOptions()).resources] == [
        "kubernetes_cluster",
        "kubernetes_stateful_set",
    ]


def test_a_replacement_file_with_an_error_is_told(tmp_path: Path) -> None:
    files = {
        "over/kustomization.yaml": "resources: [web.yaml]\nreplacements: [{path: rules.yaml}]\n",
        "over/web.yaml": WEB,
        "over/rules.yaml": "- source: {kind: ConfigMap}\n   targets: []\n",
    }
    (warning,) = build(tmp_path, files).warnings
    assert warning.code == "kustomize_left_out"
    assert "replacements not made" in warning.message
    assert warning.origin is not None
    assert warning.origin.file == "over/rules.yaml"
