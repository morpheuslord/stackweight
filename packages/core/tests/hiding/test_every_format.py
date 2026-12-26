"""A secret written in a stack appears nowhere in what a parse gives, whatever the format."""

from __future__ import annotations

import base64
import gzip
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import httpx
import pytest
from typer.testing import CliRunner

from stackweight.cli.agent_client import encode_payload
from stackweight.cli.app import app
from stackweight.hiding.stack import without_secrets
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import StackParser


def fake(word: str) -> str:
    """Return a made-up secret; it is put together here so that no file holds one."""
    return f"Fixture{word}{len(word)}x9Q"


STACKS: Final[dict[str, tuple[dict[str, str], tuple[str, ...]]]] = {
    "terraform": (
        {
            "main.tf": """
                variable "db_login" {
                  type      = string
                  default   = "<Sensitive>"
                  sensitive = true
                }
                variable "databases" {
                  sensitive = true
                  default = {
                    orders = { instance_class = "db.t3.medium", login = "<Nested>" }
                  }
                }
                variable "api_token" { default = "<ByName>" }
                variable "word" { default = "<Plain>" }
                locals {
                  url = "postgres://app:${var.db_login}@db.example.net:5432/shop"
                }
                resource "aws_db_instance" "main" {
                  engine            = "postgres"
                  instance_class    = var.databases["orders"].instance_class
                  allocated_storage = 20
                  password          = "<Literal>"
                }
                resource "aws_db_instance" "more" {
                  engine         = "postgres"
                  instance_class = "db.t3.medium"
                  password       = var.word
                }
                resource "aws_instance" "web" {
                  instance_type = "t3.small"
                  user_data     = file("${path.module}/init.sh")
                }
                resource "aws_lambda_function" "api" {
                  function_name = "api"
                  environment {
                    variables = {
                      DATABASE_URL = local.url
                      PLAIN        = var.databases["orders"].login
                      UPPER        = upper(var.db_login)
                      CODED        = base64encode(var.api_token)
                      COPIED       = aws_db_instance.main.password
                      WORD         = var.word
                      SESSION_KEY  = "k-${var.word}"
                      FROM_FILE    = trimspace(file("${path.module}/token.txt"))
                      FROM_YAML    = yamldecode(file("${path.module}/app.yaml")).db.password
                      MAIL         = "Server=mail.example.net;User=app;Password=<Pairs>"
                    }
                  }
                }
                resource "aws_ecs_task_definition" "app" {
                  family = "app"
                  container_definitions = jsonencode([{
                    name        = "app"
                    command     = ["serve", "--api-key", "<Flag>"]
                    environment = [{ name = "SESSION_SECRET", value = "<Listed>" }]
                  }])
                }
                resource "aws_ssm_parameter" "key" {
                  name  = "/app/anything"
                  type  = "SecureString"
                  value = "<Parameter>"
                }
                output "url" { value = local.url }
            """,
            "init.sh": "#!/bin/sh\necho <Script> | passwd --stdin app\n",
            "token.txt": "<TokenFile>\n",
            "app.yaml": "db:\n  password: <YamlFile>\n",
        },
        ("aws_db_instance", "aws_instance", "aws_lambda_function", "aws_ssm_parameter"),
    ),
    "terraform module": (
        {
            "main.tf": """
                module "db" {
                  source = "./db"
                  login  = "<Input>"
                }
                variable "count_of" {
                  type      = number
                  sensitive = true
                  default   = "<Misfit>"
                }
                resource "aws_sqs_queue" "jobs" { delay_seconds = var.count_of }
            """,
            "db/main.tf": """
                variable "login" { sensitive = true }
                resource "aws_lambda_function" "f" {
                  function_name = "f"
                  environment { variables = { LOGIN = "user=${var.login}" } }
                }
            """,
        },
        ("aws_lambda_function", "aws_sqs_queue"),
    ),
    "ansible": (
        {
            "site.yml": """
- hosts: localhost
  vars:
    api_token: "<Var>"
    plain: "<Plain>"
  tasks:
    - name: Database
      amazon.aws.rds_instance:
        db_instance_identifier: orders
        engine: postgres
        db_instance_class: db.t3.medium
        allocated_storage: 20
        region: eu-west-1
        master_username: app
        master_user_password: "{{ group_password }}"
    - name: Function
      amazon.aws.lambda:
        name: api
        region: eu-west-1
        runtime: python3.12
        handler: app.main
        role: arn:aws:iam::123456789012:role/api
        environment_variables:
          DATABASE_URL: "postgres://app:{{ group_password }}@db.example.net/shop"
          ANYTHING: "x-{{ api_token }}"
          SESSION_SECRET: "{{ plain }}"
          COPY: "{{ plain }}"
    - name: Quiet function
      amazon.aws.lambda:
        name: quiet
        region: eu-west-1
        runtime: python3.12
        handler: app.main
        role: arn:aws:iam::123456789012:role/api
        environment_variables:
          WORD: "<NoLog>"
      no_log: true
    - name: Server
      amazon.aws.ec2_instance:
        name: web
        region: eu-west-1
        instance_type: t3.small
        user_data: |
          #!/bin/sh
          echo <AnsibleScript> > /etc/word
""",
            "group_vars/all.yml": "group_password: <Group>\n",
        },
        ("aws_db_instance", "aws_lambda_function", "aws_instance"),
    ),
    "cloudformation": (
        {
            "template.yaml": """
AWSTemplateFormatVersion: "2010-09-09"
Parameters:
  Hidden: {Type: String, NoEcho: true, Default: <NoEcho>}
  DbPassword: {Type: String, Default: <CfnName>}
Mappings:
  Stages: {prod: {Password: <CfnMapping>, Size: 512}}
Resources:
  Api:
    Type: AWS::Lambda::Function
    Properties:
      FunctionName: api
      Runtime: python3.12
      Handler: app.main
      Role: arn:aws:iam::123456789012:role/api
      Code: {ZipFile: "WORD = '<CfnCode>'"}
      Environment:
        Variables:
          WORD: !Ref Hidden
          URL: !Sub "postgres://app:${DbPassword}@db.example.net/shop"
          OTHER: !Ref DbPassword
          API_KEY: <CfnLiteral>
          MAPPED: !FindInMap [Stages, prod, Password]
  Database:
    Type: AWS::RDS::DBInstance
    Properties:
      Engine: postgres
      DBInstanceClass: db.t3.medium
      AllocatedStorage: "20"
      MasterUserPassword: <CfnMaster>
  Server:
    Type: AWS::EC2::Instance
    Properties:
      InstanceType: t3.small
      ImageId: ami-0123456789abcdef0
      UserData:
        Fn::Base64: |
          #!/bin/sh
          echo <CfnScript> > /etc/word
""",
        },
        ("aws_lambda_function", "aws_db_instance", "aws_instance"),
    ),
    "arm": (
        {
            "azuredeploy.json": """{
  "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#",
  "contentVersion": "1.0.0.0",
  "parameters": {
    "hidden": {"type": "secureString", "defaultValue": "<ArmSecure>"},
    "settings": {"type": "secureObject", "defaultValue": {"word": "<ArmObject>"}},
    "apiToken": {"type": "string", "defaultValue": "<ArmName>"}
  },
  "variables": {
    "dbPassword": "<ArmVariable>",
    "databases": {"orders": {"password": "<ArmNested>"}}
  },
  "resources": [{
    "type": "Microsoft.Web/sites", "apiVersion": "2022-09-01", "name": "shop-web",
    "location": "westeurope", "kind": "app,linux",
    "properties": {"siteConfig": {"appSettings": [
      {"name": "WORD", "value": "[parameters('hidden')]"},
      {"name": "OBJECT", "value": "[parameters('settings').word]"},
      {"name": "OTHER", "value": "[concat('x-', parameters('apiToken'))]"},
      {"name": "FROM_VARIABLE", "value": "[variables('dbPassword')]"},
      {"name": "NESTED", "value": "[variables('databases').orders.password]"},
      {"name": "STORE", "value": "AccountName=shop;AccountKey=<ArmPairs>;Protocol=https"},
      {"name": "SESSION_SECRET", "value": "<ArmLiteral>"}
    ]}}
  }]
}""",
        },
        ("azurerm_linux_web_app",),
    ),
    "bicep": (
        {
            "main.bicep": """
@secure()
param hidden string = '<BicepSecure>'
param apiToken string = '<BicepName>'
var dbPassword = '<BicepVariable>'
resource web 'Microsoft.Web/sites@2022-09-01' = {
  name: 'shop-web'
  location: 'westeurope'
  kind: 'app,linux'
  properties: {
    siteConfig: {
      appSettings: [
        { name: 'WORD', value: hidden }
        { name: 'OTHER', value: 'x-${apiToken}' }
        { name: 'FROM_VARIABLE', value: 'x-${dbPassword}' }
        { name: 'SESSION_SECRET', value: '<BicepLiteral>' }
      ]
    }
  }
}
""",
        },
        ("azurerm_linux_web_app",),
    ),
    "kubernetes": (
        {
            "app.yaml": """
apiVersion: v1
kind: Secret
metadata: {name: app}
stringData: {word: <KubeSecret>}
---
apiVersion: v1
kind: ConfigMap
metadata: {name: app}
data:
  DATABASE_URL: postgres://app:<KubeMap>@db.example.net/shop
  SESSION_SECRET: <KubeMapName>
---
apiVersion: apps/v1
kind: Deployment
metadata: {name: app}
spec:
  selector: {matchLabels: {app: app}}
  template:
    metadata: {labels: {app: app}}
    spec:
      containers:
        - name: app
          image: app:1
          args: ["--api-key=<KubeArg>"]
          env:
            - {name: DB_PASSWORD, value: <KubeEnv>}
            - {name: CACHE_URL, value: "redis://:<KubeUrl>@cache.example.net:6379/0"}
""",
        },
        ("kubernetes_deployment", "kubernetes_config_map"),
    ),
    "helm": (
        {
            "Chart.yaml": "apiVersion: v2\nname: shop\nversion: 1.0.0\n",
            "values.yaml": "db:\n  password: <HelmValue>\n  host: db.example.net\n",
            "templates/app.yaml": """
apiVersion: apps/v1
kind: Deployment
metadata: {name: app}
spec:
  selector: {matchLabels: {app: app}}
  template:
    metadata: {labels: {app: app}}
    spec:
      containers:
        - name: app
          image: app:1
          env:
            - {name: WORD, value: {{ .Values.db.password | quote }}}
            - name: URL
              value: "postgres://app:{{ .Values.db.password }}@{{ .Values.db.host }}/shop"
---
apiVersion: v1
kind: Secret
metadata: {name: app}
data: {word: {{ .Values.db.password | b64enc }}}
""",
        },
        ("kubernetes_deployment",),
    ),
}


def _secrets(files: dict[str, str]) -> set[str]:
    words = {
        part.partition(">")[0]
        for text in files.values()
        for part in text.split("<")[1:]
        if part.partition(">")[0].isalpha()
    }
    return {fake(w) for w in words}


def _write(root: Path, files: dict[str, str]) -> set[str]:
    secrets = _secrets(files)
    for name, text in files.items():
        for part in text.split("<")[1:]:
            word = part.partition(">")[0]
            if word.isalpha():
                text = text.replace(f"<{word}>", fake(word))
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert secrets
    return secrets


def _leaked(text: str, secrets: set[str]) -> set[str]:
    """Return the secrets in a text, as they are, in capitals or as base64."""
    forms = {f: s for s in secrets for f in (s, s.upper(), base64.b64encode(s.encode()).decode())}
    return {s for f, s in forms.items() if f in text}


@pytest.fixture(params=sorted(STACKS))
def written(request: pytest.FixtureRequest, tmp_path: Path) -> tuple[Path, set[str], set[str]]:
    files, types = STACKS[request.param]
    return tmp_path, _write(tmp_path, files), set(types)


def _parse(root: Path) -> ParsedStack:
    clock = lambda: datetime(2026, 1, 1, tzinfo=UTC)  # noqa: E731
    return StackParser(clock=clock).parse(root, ParseOptions())


def test_the_result_holds_no_secret(written: tuple[Path, set[str], set[str]]) -> None:
    root, secrets, types = written
    stack = _parse(root)
    assert types <= {r.type for r in stack.resources}
    text = stack.to_canonical_json().decode()
    assert not _leaked(text, secrets)
    if "kubernetes_deployment" not in types:  # whose settings are never kept
        assert "***" in text


def test_hiding_twice_changes_nothing(written: tuple[Path, set[str], set[str]]) -> None:
    stack = _parse(written[0])
    assert without_secrets(stack) == stack


def test_the_command_line_and_the_agent_send_no_secret(
    written: tuple[Path, set[str], set[str]],
) -> None:
    root, secrets, _ = written
    out = root.parent / f"{root.name}.json"
    result = CliRunner().invoke(app, ["parse", str(root), "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert not _leaked(result.output + out.read_text(encoding="utf-8"), secrets)
    body = httpx.Request("POST", "https://sw.example", content=encode_payload(_parse(root)))
    assert not _leaked(gzip.decompress(body.content).decode(), secrets)
