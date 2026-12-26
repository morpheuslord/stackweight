"""Which settings hold a secret, and what stays when one is hidden."""

from __future__ import annotations

import base64
import json
from typing import Any

import pytest

from stackweight.hiding.files import holds_secret, secrets_of_files
from stackweight.hiding.names import is_plain_name, is_script_name, is_secret_name
from stackweight.hiding.scripts import hidden_script
from stackweight.hiding.values import (
    Hider,
    hide_message,
    hide_named,
    hide_secret,
    worth_looking_for,
)

WORD = "Fixture" + "Word7x9Q"


@pytest.mark.parametrize(
    "name",
    [
        "password",
        "DB_PASSWORD",
        "MasterUserPassword",
        "db-password",
        "dbPass",
        "spring.db.password",
        "API_KEY",
        "apiKey",
        "secret",
        "client_secret",
        "AWS_SECRET_ACCESS_KEY",
        "auth_token",
        "GITHUB_TOKEN",
        "private_key",
        "primary_access_key",
        "ConnectionString",
        "SENTRY_DSN",
        "credentials",
        "webhook_url",
        "WEBHOOK_TOKEN_URL",
        "SAS_TOKEN_URL",
        "SLACK_WEBHOOK",
        "shared_key",
        "admin_ssh_key",
        "PIN",
    ],
)  # fmt: skip
def test_a_name_that_holds_a_secret(name: str) -> None:
    assert is_secret_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "secret_arn",
        "TOKEN_URL",
        "oauth_token_endpoint",
        "secret_name",
        "password_length",
        "token_ttl",
        "enable_password_policy",
        "name",
        "manage_master_user_password",
        "access_key_id",
        "kms_key_id",
        "partition_key",
        "hash_key",
        "password_policy",
        "secrets_manager",
        "token.actions.githubusercontent.com:sub",
        "engine",
        "instance_class",
        "existingSecret",
        "secretKeyRef",
        "key_name",
        "primary_key",
        "monkey",
        "compass",
        "spin",
        "bypass_rules",
        "secret_version",
        "max_tokens_per_minute",
        "123",
    ],
)  # fmt: skip
def test_a_name_that_does_not(name: str) -> None:
    assert not is_secret_name(name)


def test_other_names() -> None:
    assert is_script_name("user_data") and is_script_name("startup-script")
    assert is_script_name("commandToExecute") and not is_script_name("user_data_replace_on_change")
    assert is_plain_name("instance_class") and is_plain_name("sku")
    assert not is_plain_name("login") and not is_plain_name("password") and not is_plain_name("")


@pytest.mark.parametrize(
    ("secret", "shown"),
    [
        (WORD, "***"),
        ("", ""),
        ("required", "required"),
        (f"postgres://app:{WORD}@db.example.net:5432/shop", "postgres://***@db.example.net:5432/***"),
        (f"jdbc:mysql://db.example.net/shop?user=a&password={WORD}", "jdbc:mysql://db.example.net/***"),
        (f"https://hooks.example.com/services/{WORD}", "https://hooks.example.com/***"),
        ("https://api.example.com/", "https://api.example.com/"),
        ("db.partner.example.com", "db.partner.example.com"),
        (f"Server=db.example.net;Password={WORD};Encrypt=True",
         "Server=db.example.net;Password=***;Encrypt=True"),
        (f'{{"username":"app","password":"{WORD}"}}', '{"username":"app","password":"***"}'),
        (f'{{"login": "{WORD}", "port": 5432}}', '{"login": "***", "port": 5432}'),
        ("arn:aws:secretsmanager:eu-west-1:123456789012:secret:db", None),
        ("${random_password.db.result}", None),
        ("{{ vault_password }}", None),
        ("eu-west-1", None),
        ("db.t3.medium", None),
        ("Standard_D2s_v5", None),
        ("10.0.0.0/16", None),
        ("203.0.113.7", "***"),
        (f"prefix-${{aws_db_instance.main.id}}-{WORD}", "***${aws_db_instance.main.id}"),
        ("***", "***"),
    ],
)  # fmt: skip
def test_what_stays_of_a_secret(secret: str, shown: str | None) -> None:
    shown = secret if shown is None else shown
    assert hide_secret(secret) == shown
    assert hide_secret(shown) == shown


def test_a_secret_object_keeps_sizes_places_and_names() -> None:
    databases = {
        "orders": {"instance_class": "db.m5.large", "name": "orders", "size": 100,
                   "login": WORD, "password": 12345678, "hosts": [WORD], "public": True}
    }  # fmt: skip
    assert hide_secret(databases) == {
        "orders": {"instance_class": "db.m5.large", "name": "orders", "size": 100,
                   "login": "***", "password": "***", "hosts": ["***"], "public": True}
    }  # fmt: skip


def test_named_values_are_hidden_in_a_variable_at_any_depth() -> None:
    given = {"db": [{"password": WORD, "user": "app"}], "url": "{{ a }}", "token": "{{ b }}"}
    shown = {"db": [{"password": "***", "user": "app"}], "url": "{{ a }}", "token": "{{ b }}"}
    assert hide_named(given) == shown
    assert hide_named("x{{ b }}", "token") == "x{{ b }}"
    assert hide_named(3600, "token") == 3600


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ([{"name": "DB_PASSWORD", "value": WORD}, {"name": "WORD", "value": "plain"}],
         [{"name": "DB_PASSWORD", "value": "***"}, {"name": "WORD", "value": "plain"}]),
        ([{"name": "DB_PASSWORD", "valueFrom": "arn:aws:ssm:eu-west-1:123456789012:parameter/a"}],
         None),
        ({"secrets": [{"name": "DB_PASSWORD", "valueFrom": "/shop/db"}]}, None),
        ({"key": "WORD", "value": WORD, "sensitive": True},
         {"key": "WORD", "value": "***", "sensitive": True}),
        (["run", "--password", WORD, "--port", "80"], ["run", "--password", "***", "--port", "80"]),
        (["run", f"--password={WORD}", "--token-ttl", "5m"],
         ["run", "--password=***", "--token-ttl", "5m"]),
        (f"mysql --password {WORD} -h db", "mysql --password *** -h db"),
        (f"db:\n  password: {WORD}\n  host: db\n", "db:\n  password: ***\n  host: db\n"),
        (f"db:\n  password: |\n    {WORD}\n  host: db\n",
         "db:\n  password: |\n    ***\n  host: db\n"),
        (f"env:\n- name: DB_PASSWORD\n  value: {WORD}\n- name: A\n  value: b\n",
         "env:\n- name: DB_PASSWORD\n  value: ***\n- name: A\n  value: b\n"),
        (f"curl -H 'Authorization: Bearer {WORD}'", "curl -H 'Authorization: Bearer ***'"),
        ({"Action": "secretsmanager:GetSecretValue",
          "Condition": {"StringEquals": {"token.actions.githubusercontent.com:sub": "repo:a/b"}}},
         None),
        ({"http_tokens": "required", "password_length": 20, "max_tokens": 4096}, None),
        ("postgres://app:${random_password.db.result}@db.example.net/shop", None),
        ("postgres://app:$DB_PASSWORD@db.example.net/shop", None),
        ("postgres://app:$(DB_PASSWORD)@db.example.net/shop", None),
        ("postgres://app:%DB_PASSWORD%@db.example.net/shop", None),
        ("postgres://app:%s@db.example.net/shop", None),
        (f"postgres://app:%24{WORD}@db.example.net/shop", "postgres://***@db.example.net/shop"),
        (f"postgres://app:$7{WORD}$x@db.example.net/shop", "postgres://***@db.example.net/shop"),
        (f"Server=db.example.net;User=app;Password={WORD}&,{WORD};Encrypt=true",
         "Server=db.example.net;User=app;Password=***;Encrypt=true"),
        (f"Endpoint=sb://bus.example.net/;SharedAccessKeyName=app;SharedAccessKey={WORD}/{WORD}=",
         "Endpoint=sb://bus.example.net/;SharedAccessKeyName=app;SharedAccessKey=***"),
        ("-----BEGIN " + f"PRIVATE KEY-----\n{WORD}\n-----END " + "PRIVATE KEY-----", "***"),
        ("id " + "AKIA" + "Z" * 16, "id ***"),
        ("ghp" + "_" + "a1" * 18, "***"),
        ("eyJ" + "a" * 12 + ".eyJ" + "b" * 12 + "." + "c" * 12, "***"),
        ("a", None),
        (5, None),
        (None, None),
    ],
)  # fmt: skip
def test_what_is_hidden_inside_a_value(value: Any, shown: Any) -> None:
    shown = value if shown is None else shown
    assert Hider().value(value) == shown
    assert Hider().value(shown) == shown


def test_names_that_yaml_reads_as_numbers() -> None:
    ports = {"ports": {80: "web", True: "on"}, "db_password": {1: WORD}}
    shown = {"ports": {80: "web", True: "on"}, "db_password": {1: "***"}}
    assert hide_named(ports) == shown
    assert Hider().value(ports) == shown
    assert Hider().mapping({"name": "db_password", 1: "x", "value": WORD}) == {
        "name": "db_password",
        1: "x",
        "value": "***",
    }


def test_the_found_secrets_are_remembered_when_they_can_be_looked_for() -> None:
    hider = Hider()
    hider.value({"password": WORD, "token": "short", "secret": ["ordinary words"], "a": {"pwd": 1}})
    assert hider.found == {WORD}
    assert not worth_looking_for("production") and not worth_looking_for("eu-west-1")


def test_a_sentence_keeps_its_words() -> None:
    kept = "variable db_password: its value does not fit"
    assert hide_message(kept) == kept
    assert hide_message(f"cannot reach redis://:{WORD}@cache:6379") == (
        "cannot reach redis://***@cache:6379"
    )
    assert hide_message(f'got password="{WORD}"') == 'got password="***"'


SCRIPT = f"""#!/bin/bash
export API_URL="https://app:{WORD}@api.partner.com/v1?token={WORD}"
aws s3 cp s3://shop-assets/app.tgz . --profile {WORD}
aws sqs send --queue-url https://sqs.eu-west-1.amazonaws.com/123456789012/jobs
echo ${{aws_db_instance.main.address}} arn:aws:sns:eu-west-1:123456789012:alerts
curl -sfL https://get.k3s.io | K3S_URL=https://10.0.0.1:6443 K3S_TOKEN={WORD} sh -
"""


@pytest.mark.parametrize("coded", [False, True])
def test_a_script_leaves_only_what_it_names(coded: bool) -> None:
    script = base64.b64encode(SCRIPT.encode()).decode() if coded else SCRIPT
    shown = hidden_script(script)
    assert WORD not in shown
    lines = shown.splitlines()
    assert lines[:3] == ["(script hidden: 6 lines)", "k3s agent", "API_URL=https://api.partner.com"]
    assert {
        "s3://shop-assets",
        "https://sqs.eu-west-1.amazonaws.com/123456789012/jobs",
        "${aws_db_instance.main.address}",
        "arn:aws:sns:eu-west-1:123456789012:alerts",
    } <= {line.removesuffix("/app.tgz") for line in lines}
    assert hidden_script(shown) == shown


def test_what_is_no_script_text() -> None:
    assert hidden_script("  ") == "  "
    assert hidden_script("${data.cloudinit_config.a.rendered}").startswith("${")
    assert hidden_script("echo hi") == "(script hidden: 1 line)"


def test_the_secrets_of_files() -> None:
    texts = {
        f"{WORD}\n",
        json.dumps({"db": {"password": f"{WORD}2", "engine": "postgres"}}),
        f"API_TOKEN={WORD}3\nMODE=fast\n",
        "1.29.4\n",
        "eu-west-1",
        "[broken: {\n",
    }
    found = secrets_of_files(texts)
    assert {WORD, f"{WORD}2", f"{WORD}3"} <= found
    assert not {"postgres", "1.29.4", "eu-west-1", "fast"} & found


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("main.tf", f'resource "aws_db_instance" "a" {{\n  password = "{WORD}"\n}}\n'),
        ("main.tf", f'variable "db_password" {{\n  default = "{WORD}"\n}}\n'),
        ("main.tf", f'variable "login" {{\n  sensitive = true\n  default = "{WORD}"\n}}\n'),
        ("main.tf", f'locals {{ url = "postgres://app:{WORD}@db.example.net/shop" }}\n'),
        ("main.bicep", f"@secure()\nparam adminPassword string = '{WORD}'\n"),
        ("site.yml", f"- hosts: all\n  vars:\n    db_password: {WORD}\n"),
        ("app.yaml", f"kind: ConfigMap\n---\napiVersion: v1\nkind: Secret\ndata: {{a: {WORD}}}\n"),
        ("app.yaml", f"env:\n  - name: API_TOKEN\n    value: {WORD}\n"),
        ("t.json", json.dumps({"Resources": {"D": {"MasterUserPassword": WORD}}})),
        ("a.cfg", "-----BEGIN " + f"PRIVATE KEY-----\n{WORD}\n"),
    ],
)  # fmt: skip
def test_code_with_a_secret_in_it(name: str, text: str) -> None:
    assert holds_secret(name, text)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("main.tf", 'resource "aws_db_instance" "a" {\n  password = var.db_password\n}\n'),
        ("main.tf", 'variable "db_password" {\n  type = string\n  sensitive = true\n}\n'),
        ("main.tf", 'variable "region" {\n  default = "eu-west-1"\n}\n'),
        ("main.tf", 'metadata_options {\n  http_tokens = "required"\n}\n'),
        ("main.tf", 'url = "postgres://app:${var.db_password}@db/shop"\n'),
        ("main.tf", 'secret_arn = "arn:aws:secretsmanager:eu-west-1:123456789012:secret:a"\n'),
        ("main.bicep", "@secure()\nparam adminPassword string\n"),
        ("site.yml", '- hosts: all\n  vars:\n    db_password: "{{ vault_password }}"\n'),
        ("app.yaml", "env:\n  - name: API_TOKEN\n    valueFrom: {secretKeyRef: {name: a}}\n"),
        ("t.yaml", "Parameters:\n  DbPassword: {Type: String, NoEcho: true, MinLength: 8}\n"),
        ("broken.yaml", "a: [\n"),
    ],
)  # fmt: skip
def test_code_without_one(name: str, text: str) -> None:
    assert not holds_secret(name, text)


@pytest.mark.parametrize("name", ["layers", "db_password"])
def test_a_list_that_shares_its_parts_is_looked_at_once(name: str) -> None:
    """Forty lines of a template can stand for a list with a million million entries."""
    value: list[Any] = [{"password": WORD, "size": 1}]
    for _ in range(40):
        value = [value, value]
    hider = Hider()
    shown = hider.named(value, name)
    while isinstance(shown, list):
        assert shown[0] is shown[-1]
        shown = shown[0]
    assert shown == {"password": "***", "size": 1}
    assert hider.found == {WORD}


def test_what_holds_no_secret_is_not_copied() -> None:
    plain = {"sizes": [{"name": "a", "size": 1}]}
    assert hide_named(plain) is plain
    assert hide_secret(plain) is plain
