"""A local OpenID Connect provider for tests. It answers through an httpx mock transport."""

from __future__ import annotations

import base64
import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

import httpx
from joserfc import jwt
from joserfc.jwk import KeySet, RSAKey

ISSUER = "https://idp.test/realms/sw"
CLIENT_ID = "stackweight"
CLIENT_SECRET = "test-client-secret"


@dataclass
class _Grant:
    claims: dict[str, Any]
    nonce: str
    challenge: str
    redirect_uri: str


@dataclass
class FakeOidcProvider:
    """Issues codes and signed ID tokens; checks PKCE and client credentials."""

    issuer: str = ISSUER
    keys: KeySet = field(
        default_factory=lambda: KeySet(
            [RSAKey.generate_key(2048, parameters={"kid": "test-1"}, private=True)]
        )
    )
    grants: dict[str, _Grant] = field(default_factory=dict)
    token_requests: int = 0
    override_claims: dict[str, Any] = field(default_factory=dict)

    def authorize(self, query: dict[str, str], claims: dict[str, Any]) -> str:
        """Act as the user approving the sign-in; return the authorisation code."""
        assert query["response_type"] == "code"
        assert query["client_id"] == CLIENT_ID
        assert query["code_challenge_method"] == "S256"
        assert "openid" in query["scope"].split()
        code = uuid.uuid4().hex
        self.grants[code] = _Grant(
            claims=claims,
            nonce=query["nonce"],
            challenge=query["code_challenge"],
            redirect_uri=query["redirect_uri"],
        )
        return code

    def transport(self) -> httpx.MockTransport:
        """Return a transport that serves discovery, keys and the token endpoint."""
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == f"{self.issuer}/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": self.issuer,
                    "authorization_endpoint": f"{self.issuer}/auth",
                    "token_endpoint": f"{self.issuer}/token",
                    "jwks_uri": f"{self.issuer}/jwks",
                    "id_token_signing_alg_values_supported": ["RS256"],
                },
            )
        if url == f"{self.issuer}/jwks":
            return httpx.Response(200, json=self.keys.as_dict(private=False))
        if url == f"{self.issuer}/token" and request.method == "POST":
            return self._token(request)
        return httpx.Response(404)

    def _token(self, request: httpx.Request) -> httpx.Response:
        self.token_requests += 1
        expected = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
        if request.headers.get("authorization") != f"Basic {expected}":
            return httpx.Response(401, json={"error": "invalid_client"})
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        grant = self.grants.pop(form.get("code", ""), None)
        if grant is None or form.get("grant_type") != "authorization_code":
            return httpx.Response(400, json={"error": "invalid_grant"})
        verifier = form.get("code_verifier", "")
        digest = hashlib.sha256(verifier.encode()).digest()
        if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != grant.challenge:
            return httpx.Response(400, json={"error": "invalid_grant"})
        if form.get("redirect_uri") != grant.redirect_uri:
            return httpx.Response(400, json={"error": "invalid_grant"})
        now = int(time.time())
        claims = {
            "iss": self.issuer,
            "aud": CLIENT_ID,
            "iat": now,
            "exp": now + 300,
            "nonce": grant.nonce,
            **grant.claims,
            **self.override_claims,
        }
        token = jwt.encode({"alg": "RS256", "kid": "test-1"}, claims, self.keys)
        return httpx.Response(
            200,
            content=json.dumps({"access_token": "at", "token_type": "Bearer", "id_token": token}),
            headers={"content-type": "application/json"},
        )
