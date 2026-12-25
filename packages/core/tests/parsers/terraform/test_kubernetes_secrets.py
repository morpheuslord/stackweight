"""The values of Kubernetes secrets written in Terraform are never kept."""

from __future__ import annotations

from pathlib import Path

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

TEXT = """
resource "kubernetes_secret_v1" "db" {
  metadata { name = "db" }
  data = { password = "tiger-1", user = "shop" }
}
resource "kubernetes_manifest" "db" {
  manifest = {
    apiVersion = "v1"
    kind       = "Secret"
    metadata   = { name = "other" }
    stringData = { password = "tiger-2" }
  }
}
resource "kubectl_manifest" "db" {
  yaml_body = <<-YAML
    apiVersion: v1
    kind: Secret
    metadata: {name: third}
    stringData: {password: tiger-3}
  YAML
}
resource "helm_release" "db" {
  name = "db"
  set_sensitive {
    name  = "auth.password"
    value = "tiger-4"
  }
}
"""


def test_secret_values_are_not_kept(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(TEXT)
    stack = parse_stack(tmp_path, ParseOptions())
    assert len([r for r in stack.resources if r.type != "kubernetes_cluster"]) == 4
    assert "tiger" not in stack.model_dump_json()
    secret = stack.resource("kubernetes_secret_v1.db")
    assert secret.attributes["data"].value == {
        "password": "(not kept)",
        "user": "(not kept)",
    }
