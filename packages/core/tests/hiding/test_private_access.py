"""Keys of Twingate, Tailscale and Cloudflare tunnels never leave the parser."""

from __future__ import annotations

from pathlib import Path

import pytest

from stackweight.hiding.names import is_secret_name
from stackweight.hiding.scripts import hidden_script
from stackweight.hiding.values import hide_message
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.private_access import clients_in_script

KEY = "-".join(("tskey", "auth", "example", "VerySecretPart"))
TUNNEL = "eyJhIjoi" + "example0" * 8


@pytest.mark.parametrize(
    "name",
    [
        *("TWINGATE_ACCESS_TOKEN", "TWINGATE_REFRESH_TOKEN", "TS_AUTHKEY", "tailscale_auth_key"),
        *("TUNNEL_TOKEN", "tunnel_secret", "tailnet_key", "tailscale_key", "twingate_api_token"),
    ],
)
def test_the_names_of_the_keys_are_secret(name: str) -> None:
    assert is_secret_name(name)


@pytest.mark.parametrize("name", ["tailnet_key_id", "remote_network_id", "tailnet", "network"])
def test_other_names_are_not(name: str) -> None:
    assert not is_secret_name(name)


def test_keys_are_hidden_in_a_text() -> None:
    said = hide_message(f"could not run tailscale up {KEY} and cloudflared {TUNNEL}")
    assert "VerySecretPart" not in said
    assert "eyJhIjoi" not in said


def test_a_hidden_script_still_tells_the_client() -> None:
    script = (
        f"#!/bin/sh\ncurl -fsSL https://tailscale.com/install.sh | sh\ntailscale up --authkey={KEY}"
    )
    hidden = hidden_script(script)
    assert "tskey" not in hidden
    assert clients_in_script(hidden) == ["tailscale"]


def test_nothing_of_a_key_is_kept_from_the_code(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(
        f'''
variable "ts_authkey" {{ default = "{KEY}" }}
resource "aws_instance" "a" {{
  instance_type = "t3.micro"
  user_data     = "tailscale up --authkey=${{var.ts_authkey}}"
}}
resource "aws_ecs_task_definition" "t" {{
  family                = "t"
  container_definitions = jsonencode([{{
    name        = "t"
    image       = "cloudflare/cloudflared"
    command     = ["tunnel", "run", "--token", "{TUNNEL}"]
    environment = [{{ name = "TWINGATE_ACCESS_TOKEN", value = "plain-secret" }}]
  }}])
}}
''',
        encoding="utf-8",
    )
    text = parse_stack(tmp_path, ParseOptions()).model_dump_json()
    for part in ("VerySecretPart", "eyJhIjoi", "plain-secret"):
        assert part not in text
