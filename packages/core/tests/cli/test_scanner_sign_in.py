"""A scan with the sign-in of its project: what cloudg gets, and what it does not get."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import TypeAdapter, ValidationError
from support.scanner import COPY, Server
from support.scanner import cloudg as cloudg

from stackweight.cli import scanner_cmd
from stackweight.security.sign_in import GivenSignIn, SignedIn, SignInDetails, SignInRefused

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in is a script")

TENANT, CLIENT, SUBSCRIPTION = (f"{n}{'0' * 7}-0000-4000-8000-{'0' * 12}" for n in "123")
AZURE = {"tenant_id": TENANT, "client_id": CLIENT, "subscription_id": SUBSCRIPTION}
SERVICE = "scanner@shop-prod.iam.gserviceaccount.com"
PROVIDER = "projects/42/locations/global/workloadIdentityPools/stackweight/providers/stackweight"
WAYS: dict[str, dict[str, Any]] = {
    "aws_role": {"role_arn": "arn:aws:iam::123456789012:role/stackweight-scanner"},
    "aws_key": {"access_key_id": "AKIAIOSFODNN7EXAMPLE"},
    "azure_app": AZURE,
    "azure_secret": AZURE,
    "google_identity": {
        "project_id": "shop-prod",
        "provider": PROVIDER,
        "service_account": SERVICE,
    },
    "google_key": {
        "project_id": "shop-prod",
        "service_account": SERVICE,
        "key_id": "0123456789abcdef",
    },
}
OWN = {
    "AWS_ACCESS_KEY_ID": "AKIAOWNOWNOWNOWNOWN1",
    "AWS_PROFILE": "own",
    "AWS_CA_BUNDLE": "/ca.pem",
    "AZURE_CLIENT_SECRET": "own-azure",
    "GOOGLE_CLOUD_PROJECT": "own-google",
}


SECRET = "the-secret"


def given(kind: str, secret: str = SECRET) -> GivenSignIn:
    return GivenSignIn.model_validate({"details": {"kind": kind, **WAYS[kind]}, "secret": secret})


@pytest.fixture
def own(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in OWN.items():
        monkeypatch.setenv(name, value)


def clouds_of(environment: dict[str, str]) -> dict[str, str]:
    begin = ("AWS_", "AZURE_", "GOOGLE_")
    return {k: v for k, v in environment.items() if k.startswith(begin)}


def test_each_way_as_the_cloud_s_library_wants_it(own: None) -> None:
    with SignedIn(
        [given("aws_role"), given("azure_app"), given("google_identity")], keep_own=True
    ) as it:
        env = clouds_of(it.environment)
        token = Path(env["AWS_WEB_IDENTITY_TOKEN_FILE"])
        assert token.read_text() == "the-secret"
        assert token.stat().st_mode & 0o777 == 0o600
        assert env["AWS_ROLE_ARN"].endswith("role/stackweight-scanner")
        assert Path(env["AZURE_FEDERATED_TOKEN_FILE"]).read_text() == "the-secret"
        account = json.loads(Path(env["GOOGLE_APPLICATION_CREDENTIALS"]).read_text())
        assert account["audience"] == f"//iam.googleapis.com/{PROVIDER}"
        assert Path(account["credential_source"]["file"]).read_text() == "the-secret"
        assert env["GOOGLE_CLOUD_PROJECT"] == "shop-prod"
        assert not set(OWN) & set(env) - {"AWS_CA_BUNDLE", "GOOGLE_CLOUD_PROJECT"}
        it.renew([given("aws_role", "newer")])
        assert token.read_text() == "newer"
        assert it.expires
    assert not token.parent.exists()


def test_keys_as_the_cloud_s_library_wants_them(own: None) -> None:
    with SignedIn(
        [given("aws_key"), given("azure_secret"), given("google_key")], keep_own=True
    ) as it:
        env = clouds_of(it.environment)
        assert env["AWS_ACCESS_KEY_ID"] == "AKIAIOSFODNN7EXAMPLE"
        assert env["AWS_SECRET_ACCESS_KEY"] == env["AZURE_CLIENT_SECRET"] == "the-secret"
        assert (env["AZURE_TENANT_ID"], env["AZURE_SUBSCRIPTION_ID"]) == (TENANT, SUBSCRIPTION)
        key = json.loads(Path(env["GOOGLE_APPLICATION_CREDENTIALS"]).read_text())
        assert (key["type"], key["private_key"]) == ("service_account", "the-secret")
        assert key["token_uri"] == "https://oauth2.googleapis.com/token"
        assert "AWS_PROFILE" not in env
        assert env["AWS_CONFIG_FILE"] == env["AWS_SHARED_CREDENTIALS_FILE"] == os.devnull
        assert not it.expires


def test_the_scanner_s_own_sign_in_counts_only_where_it_may(own: None) -> None:
    with SignedIn([given("aws_key")], keep_own=True) as it:
        env = it.environment
        assert env["AWS_ACCESS_KEY_ID"] == "AKIAIOSFODNN7EXAMPLE"
        assert env["AZURE_CLIENT_SECRET"] == "own-azure"
    with SignedIn([given("aws_key")], keep_own=False) as it:
        assert "own" not in " ".join(clouds_of(it.environment).values())
    with SignedIn([], keep_own=True) as it:
        assert it.environment == dict(os.environ)


@pytest.mark.parametrize(
    "wrong",
    [
        {"kind": "aws_role", "role_arn": "arn:aws:iam::123456789012:user/me"},
        {"kind": "aws_key", "access_key_id": "ASIAIOSFODNN7EXAMPLE"},
        {"kind": "azure_app", **AZURE, "tenant_id": "example.com"},
        {"kind": "google_identity", **WAYS["google_identity"], "provider": "projects/x"},
        {"kind": "google_key", **WAYS["google_key"], "service_account": "a@example.com"},
        {"kind": "google_key", **WAYS["google_key"], "token_uri": "http://10.0.0.1/"},
    ],
)
def test_what_is_no_sign_in(wrong: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(SignInDetails).validate_python(wrong)


def signing_in(server: Server, *kinds: str) -> list[int]:
    """Have a server hand out sign-ins; returns how often it was asked."""
    asked: list[int] = []
    answer = server.answer

    def with_sign_ins(request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/sign-in"):
            return answer(request)
        asked.append(1)
        rows = [
            {"details": {"kind": k, **WAYS[k]}, "secret": f"secret-{len(asked)}"} for k in kinds
        ]
        return httpx.Response(200, json=rows)

    server.answer = with_sign_ins  # type: ignore[method-assign]
    return asked


SAYS = 'open(os.environ["NOTES"] + ".env", "w").write(json.dumps(dict(os.environ)))\n' + COPY


def test_a_scan_with_the_project_s_sign_in(cloudg: Callable[[str], Path], own: None) -> None:
    notes = cloudg(SAYS)
    server = Server({"sign_ins": ["aws"], "own": False})
    asked = signing_in(server, "aws_role")
    assert server.scanner(("azure",), logs=("s3://logs/x", 7)).turn()
    assert server.last()[0] == "result", server.last()
    assert len(asked) == 1
    assert ("progress", {"step": "Signing in"}) in server.told
    env = clouds_of(json.loads(Path(f"{notes}.env").read_text()))
    assert env["AWS_ROLE_ARN"] == WAYS["aws_role"]["role_arn"]
    assert env["AWS_DEFAULT_REGION"] == "eu-west-1"
    assert "own" not in " ".join(env.values())
    assert not Path(env["AWS_WEB_IDENTITY_TOKEN_FILE"]).exists()  # it is over
    assert server.last()[1].logs is None


def test_a_long_scan_gets_newer_tokens(
    cloudg: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    wait = """
token = os.environ["AWS_WEB_IDENTITY_TOKEN_FILE"]
until = time.monotonic() + 10
while open(token).read() == "secret-1" and time.monotonic() < until:
    time.sleep(0.05)
assert open(token).read() != "secret-1"
"""
    cloudg(wait + COPY)
    monkeypatch.setattr(scanner_cmd, "SAY_EVERY", 0.0)
    monkeypatch.setattr(scanner_cmd, "RENEW_EVERY", 0.0)
    server = Server({"sign_ins": ["aws"]})
    asked = signing_in(server, "aws_role")
    assert server.scanner().turn()
    assert server.last()[0] == "result", server.last()
    assert len(asked) >= 2


REFUSED = """Traceback (most recent call last):
  File "<string>", line 1, in <module>
botocore.exceptions.ClientError: An error occurred (AccessDenied) when calling the \
AssumeRoleWithWebIdentity operation: Not authorized to perform sts:AssumeRoleWithWebIdentity"""


def test_a_refused_sign_in_ends_the_scan_with_the_reason(
    cloudg: Callable[[str], Path], tmp_path: Path
) -> None:
    notes = cloudg(COPY)
    python = tmp_path / "python"
    python.write_text(f"#!/bin/sh\ncat >&2 <<'END'\n{REFUSED}\nEND\nexit 1\n", encoding="utf-8")
    python.chmod(0o755)
    (tmp_path / "bin" / "cloudg").write_text(f"#!{python}\n", encoding="utf-8")
    server = Server({"sign_ins": ["aws"]})
    signing_in(server, "aws_role")
    assert server.scanner().turn()
    what, body = server.last()
    assert what == "failed"
    assert body["error"].startswith("AWS did not accept the sign-in of this project: An error")
    assert body["error"].endswith("sts:AssumeRoleWithWebIdentity")
    assert not notes.exists()  # nothing was read
    with SignedIn([given("aws_role")], keep_own=False) as it, pytest.raises(SignInRefused):
        it.check()


def test_a_cloud_that_nobody_signs_in_to(cloudg: Callable[[str], Path]) -> None:
    cloudg(COPY)
    server = Server({"clouds": ["gcp"], "sign_ins": ["aws"], "own": False})
    assert server.scanner(("gcp",)).turn()
    assert "there is a sign-in to AWS only" in server.last()[1]["error"]
