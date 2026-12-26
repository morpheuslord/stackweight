"""Every format in one upload: each file goes to one parser, and look-alikes to none."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from stackweight.ingest.archive import extract_archive
from stackweight.ingest.inventory import detect_stack
from stackweight.models.parsed_stack import Framework, ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

ARM_SCHEMA = "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#"
CDK_MANIFEST = """{"version": "48.0.0", "artifacts": {"Shop": {
  "type": "aws:cloudformation:stack", "environment": "aws://111111111111/eu-west-1",
  "properties": {"templateFile": "Shop.template.json"}}}}"""
CDK_TEMPLATE = """{"Resources": {"JobsQueue1A2B": {"Type": "AWS::SQS::Queue",
  "Metadata": {"aws:cdk:path": "Shop/Jobs/Resource"}}}}"""
BICEP = """param location string = 'westeurope'
module address 'modules/address.bicep' = {name: 'address', params: {location: location}}
"""
ADDRESS = """param location string
resource ip 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: 'web'
  location: location
  sku: {name: 'Standard'}
}
"""
COMPILED = f"""{{"$schema": "{ARM_SCHEMA}", "contentVersion": "1.0.0.0",
  "metadata": {{"_generator": {{"name": "bicep", "version": "0.38.5.1644"}}}},
  "resources": [{{"type": "Microsoft.Network/publicIPAddresses", "apiVersion": "2024-05-01",
    "name": "web", "location": "westeurope"}}]}}"""
ARM = f"""{{"$schema": "{ARM_SCHEMA}", "contentVersion": "1.0.0.0",
  "resources": [{{"type": "Microsoft.Storage/storageAccounts", "apiVersion": "2024-01-01",
    "name": "stassets", "location": "westeurope", "sku": {{"name": "Standard_LRS"}},
    "kind": "StorageV2"}}]}}"""
CLOUDFORMATION = """AWSTemplateFormatVersion: "2010-09-09"
Resources:
  Uploads: {Type: AWS::S3::Bucket}
"""
PLAYBOOK = """- hosts: localhost
  tasks:
    - name: Deploy the bucket stack
      amazon.aws.cloudformation: {stack_name: buckets, template: ../aws/buckets.yaml}
    - name: Alerts
      amazon.aws.s3_bucket: {name: shop-alerts, region: eu-west-1}
"""


def manifest(name: str, replicas: str = "1") -> str:
    """Return a Deployment."""
    return f"""apiVersion: apps/v1
kind: Deployment
metadata: {{name: {name}}}
spec:
  replicas: {replicas}
  selector: {{matchLabels: {{app: {name}}}}}
  template:
    metadata: {{labels: {{app: {name}}}}}
    spec:
      containers:
        - {{name: app, image: nginx, resources: {{requests: {{cpu: 100m, memory: 64Mi}}}}}}
"""


STACK = {
    "terraform/main.tf": 'resource "aws_sqs_queue" "mail" {\n  name = "mail"\n}\n',
    "ansible/site.yml": PLAYBOOK,
    "aws/buckets.yaml": CLOUDFORMATION,
    "cdk/cdk.json": '{"app": "node shop.js"}',
    "cdk/cdk.out/manifest.json": CDK_MANIFEST,
    "cdk/cdk.out/Shop.template.json": CDK_TEMPLATE,
    "azure/main.bicep": BICEP,
    "azure/main.json": COMPILED,
    "azure/modules/address.bicep": ADDRESS,
    "arm/azuredeploy.json": ARM,
    "k8s/web.yaml": manifest("web"),
    "overlay/kustomization.yaml": "resources: [cache.yaml]\nnamespace: shop\n",
    "overlay/cache.yaml": manifest("cache"),
    "chart/Chart.yaml": "apiVersion: v2\nname: jobs\nversion: 1.0.0\n",
    "chart/values.yaml": "replicas: 2\n",
    "chart/templates/jobs.yaml": manifest("jobs", "{{ .Values.replicas }}"),
}
"""One small deployment in every format."""

ROOTS: dict[Framework, list[str]] = {
    "terraform": ["terraform"],
    "ansible": ["ansible"],
    "cdk": ["cdk"],
    "cloudformation": ["aws/buckets.yaml"],
    "bicep": ["azure/main.bicep"],
    "arm": ["arm/azuredeploy.json"],
    "kubernetes": ["chart", "k8s", "overlay"],
}

ADDRESSES = {
    "aws_sqs_queue.mail",
    "ansible.site.alerts.aws_s3_bucket",
    "cloudformation.aws_s3_bucket.Uploads",
    "cdk.aws_sqs_queue.Shop/Jobs",
    "bicep.module.address.azurerm_public_ip.ip",
    "arm.azurerm_storage_account.stassets",
    "kubernetes.chart:kubernetes_deployment.default/jobs",
    "kubernetes.k8s:kubernetes_deployment.default/web",
    "kubernetes.overlay:kubernetes_deployment.shop/cache",
}
CLUSTERS = {f"kubernetes.{root}:kubernetes_cluster.cluster" for root in ("chart", "k8s", "overlay")}

LOOK_ALIKES = {
    "docker-compose.yaml": "services:\n  web: {image: nginx}\n",
    ".github/workflows/deploy.yml": "on: push\njobs:\n  a: {runs-on: ubuntu-latest, steps: []}\n",
    "openapi.yaml": "openapi: 3.0.0\ninfo: {title: Resources}\npaths: {}\n",
    "package.json": '{"name": "shop", "resources": {"a": {"Type": "AWS::S3"}}}',
    "tsconfig.json": '{"$schema": "https://json.schemastore.org/tsconfig"}',
    "aws/buckets.parameters.json": '[{"ParameterKey": "A", "ParameterValue": "b"}]',
    "arm/azuredeploy.parameters.json": ARM_SCHEMA.join(
        ['{"$schema": "', '", "parameters": {}}']
    ).replace("deploymentTemplate", "deploymentParameters"),
    "arm/createUiDefinition.json": '{"$schema": "https://schema.management.azure.com/schemas/'
    '0.1.2-preview/CreateUIDefinition.MultiVm.json#", "handler": "Microsoft.Azure.CreateUIDef"}',
    "skaffold.yaml": "apiVersion: skaffold/v4beta11\nkind: Config\nbuild: {}\n",
    "eksctl.yaml": "apiVersion: eksctl.io/v1alpha5\nkind: ClusterConfig\nmetadata: {name: a}\n",
    "ansible/templates/web.yaml.j2": "apiVersion: v1\nkind: Service\nmetadata: {name: '{{ x }}'}\n",
    "locales/resources.json": '{"Resources": {"title": "Type: AWS::S3::Bucket"}}',
}
"""Files that share words with a format and belong to none."""


def upload(tmp_path: Path, files: dict[str, str]) -> Path:
    archive = tmp_path / "stack.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return extract_archive(archive, tmp_path / "stack").root


def warnings(stack: ParsedStack) -> list[str]:
    """Return the warnings, without the two that this stack is made to give."""
    expected = ("azure_compiled_skipped", "ansible_module_not_mapped")
    return [w.message for w in stack.warnings if w.code not in expected]


@pytest.mark.parametrize("extra", [{}, LOOK_ALIKES], ids=["alone", "among-look-alikes"])
def test_each_format_claims_its_own_files(tmp_path: Path, extra: dict[str, str]) -> None:
    root = upload(tmp_path, {**extra, **STACK})
    found = {k: [r.as_posix() for r in v] for k, v in detect_stack(root).roots.items()}
    assert found == ROOTS
    stack = parse_stack(root, ParseOptions())
    assert stack.stack_kind == "mixed"
    assert {r.address for r in stack.resources} == ADDRESSES | CLUSTERS
    assert warnings(stack) == []


def test_look_alikes_alone_are_no_stack(tmp_path: Path) -> None:
    assert detect_stack(upload(tmp_path, LOOK_ALIKES)).kind == "empty"


def test_each_format_takes_the_values_it_knows(tmp_path: Path) -> None:
    root = upload(tmp_path, STACK)
    values = {"location": "northeurope", "AWS::Region": "eu-north-1", "typo": "x"}
    stack = parse_stack(root, ParseOptions(var_overrides=values))
    regions = {r.address: r.placement.region.value for r in stack.resources}
    assert regions["bicep.module.address.azurerm_public_ip.ip"] == "northeurope"
    assert regions["cloudformation.aws_s3_bucket.Uploads"] == "eu-north-1"
    assert warnings(stack) == []


def test_a_misspelt_value_is_named_once_when_no_root_knows_it(tmp_path: Path) -> None:
    files = {"a.bicep": BICEP, "b.bicep": BICEP + "param size string = 's'\n"}
    root = upload(tmp_path, {**files, "modules/address.bicep": ADDRESS})
    values = {"size": "m", "sizee": "l"}
    stack = parse_stack(root, ParseOptions(var_overrides=values))
    assert warnings(stack) == [
        "nothing in the code takes a value for sizee, so the one given is not used"
    ]
