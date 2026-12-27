"""Hiding secrets changes neither the links, nor what is priced, nor what is outside."""

from __future__ import annotations

from pathlib import Path

from stackweight.catalog.loader import Catalog
from stackweight.graph import StackGraph, build_graph
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

WORD = "Fixture" + "Word7x9Q"


def _parsed(root: Path, files: dict[str, str]) -> ParsedStack:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    stack = parse_stack(root, ParseOptions())
    assert WORD not in stack.to_canonical_json().decode()
    return stack


def _graph(root: Path, files: dict[str, str]) -> StackGraph:
    return build_graph(_parsed(root, files), Catalog.load_builtin())


def test_the_services_an_address_in_a_secret_names_stay(tmp_path: Path) -> None:
    graph = _graph(
        tmp_path,
        {
            "main.tf": f"""
                variable "database" {{
                  sensitive = true
                  default   = "postgres://app:{WORD}@ep-1.eu.neon.tech/shop"
                }}
                resource "aws_lambda_function" "api" {{
                  function_name = "api"
                  environment {{ variables = {{ DATABASE_URL = var.database }} }}
                }}
                resource "aws_instance" "web" {{
                  instance_type = "t3.small"
                  user_data     = file("${{path.module}}/init.sh")
                }}
            """,
            "init.sh": f'#!/bin/sh\nexport PAY_URL="https://k:{WORD}@api.stripe.com/v1"\n',
        },
    )
    calls = {(e.source, e.target) for e in graph.edges if e.target.startswith("outside.")}
    assert calls == {
        ("aws_lambda_function.api", "outside.ep-1.eu.neon.tech"),
        ("aws_instance.web", "outside.api.stripe.com"),
    }


def test_the_cluster_a_script_installs_stays(tmp_path: Path) -> None:
    graph = _graph(
        tmp_path,
        {
            "main.tf": f"""
                provider "aws" {{ region = "eu-west-1" }}
                resource "aws_instance" "server" {{
                  instance_type = "t3.large"
                  user_data     = "#!/bin/sh\\ncurl -sfL https://get.k3s.io | K3S_TOKEN={WORD} sh -"
                }}
                resource "aws_instance" "agent" {{
                  count         = 2
                  instance_type = "t3.large"
                  user_data     = "#!/bin/sh\\nK3S_URL=https://a:6443 sh k3s.sh; k3s agent"
                }}
            """,
            "app.yaml": """
apiVersion: apps/v1
kind: Deployment
metadata: {name: app}
spec:
  replicas: 2
  selector: {matchLabels: {app: app}}
  template:
    metadata: {labels: {app: app}}
    spec: {containers: [{name: app, image: "app:1", resources: {requests: {cpu: 500m}}}]}
""",
        },
    )
    machines = {"aws_instance.server", "aws_instance.agent[0]", "aws_instance.agent[1]"}
    joined = {a for e in graph.edges for a in (e.source, e.target)}
    assert machines <= joined


def test_a_secret_object_keeps_what_decides_the_price(tmp_path: Path) -> None:
    stack = _parsed(
        tmp_path,
        {
            "main.tf": f"""
                variable "databases" {{
                  type      = map(object({{ instance_class=string, size=number, word=string }}))
                  sensitive = true
                  default = {{
                    a = {{ instance_class = "db.t3.medium", size = 50, word = "{WORD}" }}
                    b = {{ instance_class = "db.m5.large", size = 100, word = "{WORD}" }}
                  }}
                }}
                resource "aws_db_instance" "all" {{
                  for_each          = var.databases
                  instance_class    = each.value.instance_class
                  allocated_storage = each.value.size
                  engine            = "postgres"
                  password          = each.value.word
                }}
            """,
        },
    )
    sizes = {
        r.address: (r.attributes["instance_class"].value, r.attributes["allocated_storage"].value)
        for r in stack.resources
    }
    assert sizes == {
        'aws_db_instance.all["a"]': ("db.t3.medium", 50),
        'aws_db_instance.all["b"]': ("db.m5.large", 100),
    }


def test_every_copy_of_many_secrets_is_found(tmp_path: Path) -> None:
    words = [f"{WORD}{n}" for n in range(120)] + [f"{n}{WORD}" for n in range(120)]
    secrets = "\n".join(f'APP{n}_TOKEN = "{w}"' for n, w in enumerate(words))
    copies = "\n".join(f'COPY{n} = "a {w}, b"' for n, w in enumerate(words))
    stack = _parsed(
        tmp_path,
        {
            "main.tf": f"""
                resource "aws_lambda_function" "f" {{
                  function_name = "f"
                  environment {{ variables = {{ {secrets}\n{copies} }} }}
                }}
            """
        },
    )
    blocks = stack.resources[0].attributes["environment"].value
    assert isinstance(blocks, list) and isinstance(blocks[0], dict)
    held = blocks[0]["variables"]
    assert isinstance(held, dict) and len(held) == 480
    assert set(held.values()) == {"***", "a ***, b"}


def test_two_hidden_names_are_not_taken_for_the_same_thing(tmp_path: Path) -> None:
    queue = f"""
        variable "prefix" {{
          sensitive = true
          default   = "{WORD}%s"
        }}
        resource "aws_sqs_queue" "q" {{ name = "${{var.prefix}}-events" }}
        resource "aws_lambda_function" "f" {{
          function_name = "f%s"
          environment {{ variables = {{ QUEUE_NAME = "${{var.prefix}}-events" }} }}
        }}
    """
    stack = _parsed(tmp_path, {"a/main.tf": queue % ("a", "a"), "b/main.tf": queue % ("b", "b")})
    assert [r.attributes["name"].value for r in stack.resources if r.type == "aws_sqs_queue"] == [
        "***-events",
        "***-events",
    ]
    assert not stack.links and not stack.overlaps


def test_what_the_code_marks_sensitive_is_hidden_and_the_rest_is_read(tmp_path: Path) -> None:
    stack = _parsed(
        tmp_path,
        {
            "main.tf": f"""
                locals {{
                  token = sensitive("{WORD}")
                  big   = startswith("prod-eu", "prod") && endswith("prod-eu", "eu")
                }}
                resource "aws_instance" "a" {{
                  instance_type = nonsensitive(sensitive(local.big ? "m6i.large" : "t3.micro"))
                  tags = {{ Owner = local.token, Copy = "x-{WORD}", Has = strcontains("abc", "b") }}
                }}
            """,
        },
    )
    attributes = stack.resources[0].attributes
    assert attributes["instance_type"].value == "m6i.large"
    tags = attributes["tags"].value
    assert isinstance(tags, dict)
    assert tags["Has"] is True


def test_a_password_of_words_is_hidden_when_a_file_holds_nothing_else(tmp_path: Path) -> None:
    stack = _parsed(
        tmp_path,
        {
            "main.tf": """
                resource "aws_lambda_function" "api" {
                  function_name = "api"
                  environment {
                    variables = {
                      A = file("${path.module}/word.txt")
                      B = trimspace(file("${path.module}/word.txt"))
                      C = "login ${trimspace(file("${path.module}/word.txt"))}"
                      D = trimspace(file("${path.module}/name.txt"))
                    }
                  }
                }
            """,
            "word.txt": "correct-horse-battery-staple\n",
            "name.txt": "orders-production\n",
        },
    )
    text = stack.model_dump_json()
    assert "correct-horse" not in text
    assert "orders-production" in text
