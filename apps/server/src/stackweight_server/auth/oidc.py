"""OpenID Connect sign-in (authorisation code flow with PKCE)."""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from typing import Any

import httpx
import structlog
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet
from pydantic import BaseModel, ConfigDict, ValidationError
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.auth.tokens import hash_token, new_token, tokens_equal
from stackweight_server.db.models import User
from stackweight_server.errors import ServerError
from stackweight_server.rbac.permissions import OrgRole
from stackweight_server.repositories.orgs import OrgRepository
from stackweight_server.repositories.users import UserRepository
from stackweight_server.settings import Settings

_log = structlog.get_logger(__name__)

STATE_COOKIE = "sw_oidc"
CALLBACK_PATH = "/api/v1/auth/oidc/callback"
COOKIE_PATH = "/api/v1/auth/oidc"
STATE_TTL_SECONDS = 600
_STATE_KEY = "sw:oidc-state:"
_ALLOWED_ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384"]
_LEEWAY_SECONDS = 60
_DISCOVERY_TTL_SECONDS = 3600


class OidcError(ServerError):
    """A single sign-on attempt failed.

    Attributes:
        code: Short reason shown to the browser: ``invalid_state``, ``provider_error``,
            ``email_not_verified`` or ``no_account``.
    """

    def __init__(self, code: str, message: str) -> None:
        """Record the code and a message for the server log."""
        super().__init__(message)
        self.code = code


class _PendingLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nonce: str
    code_verifier: str
    browser_hash: str
    remember: bool = False


@dataclass(frozen=True, slots=True)
class LoginStart:
    """Where to send the browser, and the value of the cookie that binds the attempt to it."""

    url: str
    browser_binding: str


@dataclass(frozen=True, slots=True)
class OidcSignIn:
    """A finished single sign-on: the user, and whether "Keep me signed in" was ticked."""

    user: User
    remember: bool


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class OidcService:
    """Runs the OpenID Connect code flow against the configured provider.

    Args:
        settings: Supplies the issuer, client credentials, scopes and the public URL.
        redis: Keeps pending sign-ins (state, nonce, PKCE verifier) for ten minutes.
        http: Client for the provider's discovery, key and token endpoints.
    """

    def __init__(self, settings: Settings, redis: Redis, http: httpx.AsyncClient) -> None:
        """Keep the collaborators; nothing is fetched until the first sign-in."""
        if settings.oidc_issuer is None or settings.oidc_client_id is None:
            raise ServerError("single sign-on is not configured")
        self._settings = settings
        self._issuer = str(settings.oidc_issuer).rstrip("/")
        self._client_id = settings.oidc_client_id
        secret = settings.oidc_client_secret
        self._client_secret = secret.get_secret_value() if secret else ""
        self._redis = redis
        self._http = http
        self._discovery: dict[str, Any] | None = None
        self._discovery_at = 0.0
        self._keys: KeySet | None = None
        base = str(settings.public_base_url).rstrip("/")
        self.redirect_uri = base + CALLBACK_PATH

    @property
    def provider(self) -> str:
        """The provider name stored with linked identities."""
        return self._settings.oidc_provider_name

    async def start(self, *, remember: bool = False) -> LoginStart:
        """Begin a sign-in: store state, nonce and PKCE verifier; build the provider URL.

        ``remember`` is kept with the state and returned by ``finish``.
        """
        discovery = await self._discover()
        state, nonce = new_token(), new_token()
        verifier = secrets.token_urlsafe(64)
        browser_binding = new_token()
        pending = _PendingLogin(
            nonce=nonce,
            code_verifier=verifier,
            browser_hash=hash_token(browser_binding),
            remember=remember,
        )
        await self._redis.set(
            _STATE_KEY + hash_token(state), pending.model_dump_json(), ex=STATE_TTL_SECONDS
        )
        params = {
            "response_type": "code",
            "client_id": self._client_id,
            "redirect_uri": self.redirect_uri,
            "scope": " ".join(self._settings.oidc_scopes),
            "state": state,
            "nonce": nonce,
            "code_challenge": _pkce_challenge(verifier),
            "code_challenge_method": "S256",
        }
        url = httpx.URL(str(discovery["authorization_endpoint"]), params=params)
        return LoginStart(url=str(url), browser_binding=browser_binding)

    async def finish(
        self,
        db: AsyncSession,
        *,
        state: str | None,
        code: str | None,
        error: str | None,
        browser_binding: str | None,
    ) -> OidcSignIn:
        """Complete a sign-in and return the matching user.

        Raises:
            OidcError: The state is unknown, used or from another browser; the provider
                refused; the ID token is not valid; the email is not verified; or no account
                matches and sign-up is not allowed.
        """
        pending = await self._take_state(state, browser_binding)
        if error is not None or not code:
            raise OidcError("provider_error", "the provider returned an error")
        claims = await self._exchange(code, pending)
        return OidcSignIn(user=await self._user_for(db, claims), remember=pending.remember)

    async def _take_state(self, state: str | None, browser_binding: str | None) -> _PendingLogin:
        if not state or len(state) > 128:
            raise OidcError("invalid_state", "missing state")
        raw = await self._redis.getdel(_STATE_KEY + hash_token(state))
        if raw is None:
            raise OidcError("invalid_state", "unknown or used state")
        try:
            pending = _PendingLogin.model_validate_json(raw)
        except ValidationError as exc:
            raise OidcError("invalid_state", "corrupt state") from exc
        if not browser_binding or not tokens_equal(
            hash_token(browser_binding), pending.browser_hash
        ):
            raise OidcError("invalid_state", "state belongs to another browser")
        return pending

    async def _discover(self) -> dict[str, Any]:
        fresh = time.monotonic() - self._discovery_at < _DISCOVERY_TTL_SECONDS
        if self._discovery is not None and fresh:
            return self._discovery
        data = await self._get_json(f"{self._issuer}/.well-known/openid-configuration")
        if str(data.get("issuer", "")).rstrip("/") != self._issuer:
            raise OidcError("provider_error", "discovery issuer does not match OIDC_ISSUER")
        for name in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not str(data.get(name, "")).startswith("https://"):
                raise OidcError("provider_error", f"discovery {name} is missing or not https")
        self._discovery, self._discovery_at, self._keys = data, time.monotonic(), None
        return data

    async def _get_json(self, url: str) -> dict[str, Any]:
        try:
            response = await self._http.get(url, headers={"Accept": "application/json"})
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise OidcError("provider_error", f"cannot read {url}") from exc
        if not isinstance(data, dict):
            raise OidcError("provider_error", f"{url} did not return an object")
        return data

    async def _key_set(self, *, refresh: bool = False) -> KeySet:
        if self._keys is None or refresh:
            discovery = await self._discover()
            data = await self._get_json(str(discovery["jwks_uri"]))
            try:
                self._keys = KeySet.import_key_set(data)  # type: ignore[arg-type]
            except (JoseError, ValueError, TypeError) as exc:
                raise OidcError("provider_error", "the provider's keys cannot be read") from exc
        return self._keys

    async def _exchange(self, code: str, pending: _PendingLogin) -> dict[str, Any]:
        discovery = await self._discover()
        try:
            response = await self._http.post(
                str(discovery["token_endpoint"]),
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": self.redirect_uri,
                    "code_verifier": pending.code_verifier,
                },
                auth=(self._client_id, self._client_secret),
                headers={"Accept": "application/json"},
            )
            body = response.json() if response.status_code == 200 else {}
        except (httpx.HTTPError, ValueError) as exc:
            raise OidcError("provider_error", "token request failed") from exc
        id_token = body.get("id_token") if isinstance(body, dict) else None
        if not isinstance(id_token, str):
            raise OidcError("provider_error", f"token endpoint answered {response.status_code}")
        return await self._validate(id_token, pending.nonce)

    async def _validate(self, id_token: str, nonce: str) -> dict[str, Any]:
        try:
            token = jwt.decode(id_token, await self._key_set(), algorithms=_ALLOWED_ALGORITHMS)
        except JoseError:
            try:
                keys = await self._key_set(refresh=True)
                token = jwt.decode(id_token, keys, algorithms=_ALLOWED_ALGORITHMS)
            except (JoseError, ValueError) as exc:
                raise OidcError("provider_error", "ID token signature is not valid") from exc
        except ValueError as exc:
            raise OidcError("provider_error", "ID token cannot be read") from exc
        claims = dict(token.claims)
        issuer = str((await self._discover())["issuer"])
        registry = jwt.JWTClaimsRegistry(
            leeway=_LEEWAY_SECONDS,
            iss={"essential": True, "value": issuer},
            sub={"essential": True},
            exp={"essential": True},
            iat={"essential": True},
        )
        try:
            registry.validate(claims)
        except JoseError as exc:
            raise OidcError("provider_error", f"ID token claim check failed: {exc.error}") from exc
        audience = claims.get("aud")
        audiences = audience if isinstance(audience, list) else [audience]
        if self._client_id not in audiences:
            raise OidcError("provider_error", "ID token audience does not include this client")
        if len(audiences) > 1 and claims.get("azp") != self._client_id:
            raise OidcError("provider_error", "ID token azp does not name this client")
        if not isinstance(claims.get("nonce"), str) or not tokens_equal(claims["nonce"], nonce):
            raise OidcError("provider_error", "ID token nonce does not match")
        return claims

    async def _user_for(self, db: AsyncSession, claims: dict[str, Any]) -> User:
        email = claims.get("email")
        verified = claims.get("email_verified")
        if not isinstance(email, str) or "@" not in email or verified not in (True, "true"):
            raise OidcError("email_not_verified", "the provider did not confirm the email")
        subject = str(claims["sub"])[:255]
        users = UserRepository(db)
        user = await users.get_by_identity(self.provider, subject)
        if user is None:
            user = await users.get_by_email(email)
            if user is None:
                user = await self._sign_up(db, email, claims)
            await users.add_identity(user.id, self.provider, subject)
        if user.disabled_at is not None:
            raise OidcError("no_account", "the account is disabled")
        return user

    async def _sign_up(self, db: AsyncSession, email: str, claims: dict[str, Any]) -> User:
        orgs = OrgRepository(db)
        open_orgs = await orgs.list_allowing_sso_signup()
        if not open_orgs:
            raise OidcError("no_account", "no account matches and sign-up is off")
        name = claims.get("name")
        user = await UserRepository(db).add(
            email[:320], display_name=name[:200] if isinstance(name, str) else None
        )
        for org in open_orgs:
            await orgs.add_member(org.id, user.id, OrgRole.MEMBER)
        _log.info("sso_user_created", user_id=str(user.id), orgs=len(open_orgs))
        return user
