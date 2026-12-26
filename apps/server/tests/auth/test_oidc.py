import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pyotp
from fastapi import FastAPI
from httpx import AsyncClient
from server_support.actors import client_for, make_user, services
from server_support.fake_oidc import FakeOidcProvider

from stackweight_server.auth.crypto import SecretBox
from stackweight_server.db.models import User
from stackweight_server.rbac.permissions import OrgRole
from stackweight_server.repositories.orgs import OrgRepository
from stackweight_server.repositories.users import UserRepository

CALLBACK = "/api/v1/auth/oidc/callback"


async def _start(http: AsyncClient) -> dict[str, str]:
    response = await http.get("/api/v1/auth/oidc/login")
    assert response.status_code == 302
    location = urlparse(response.headers["location"])
    assert location.netloc == "idp.test"
    query = {k: v[0] for k, v in parse_qs(location.query).items()}
    assert query["redirect_uri"] == "https://sw.test/api/v1/auth/oidc/callback"
    return query


async def _sign_in(http: AsyncClient, provider: FakeOidcProvider, claims: dict[str, Any]) -> Any:
    query = await _start(http)
    code = provider.authorize(query, claims)
    return await http.get(CALLBACK, params={"code": code, "state": query["state"]})


def _error(response: Any) -> str | None:
    assert response.status_code == 302, response.text
    return parse_qs(urlparse(response.headers["location"]).query).get("sso_error", [None])[0]


async def test_oidc_login_redirect_uses_pkce_state_and_nonce(oidc_app: FastAPI) -> None:
    async with client_for(oidc_app) as http:
        first, second = await _start(http), await _start(http)
    assert first["state"] != second["state"]
    assert first["nonce"] != second["nonce"]
    assert len(first["code_challenge"]) == 43


async def test_oidc_not_configured_is_404(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/auth/oidc/login")).status_code == 404
    assert (await client.get(CALLBACK, params={"code": "x", "state": "y"})).status_code == 404


async def test_a_provider_that_is_away_leads_back_to_the_sign_in_page(oidc_app: FastAPI) -> None:
    oidc = services(oidc_app).oidc
    assert oidc is not None

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    oidc._http = httpx.AsyncClient(transport=httpx.MockTransport(refuse))
    async with client_for(oidc_app) as http:
        response = await http.get("/api/v1/auth/oidc/login")
    assert _error(response) == "provider_error"
    assert response.headers["location"].startswith("https://sw.test/sign-in?")


async def test_oidc_links_existing_identity(
    oidc_app: FastAPI, oidc_provider: FakeOidcProvider
) -> None:
    user = await make_user(oidc_app, "ada@example.com")
    claims = {"sub": "sub-ada", "email": "ADA@example.com", "email_verified": True}
    async with client_for(oidc_app) as http:
        response = await _sign_in(http, oidc_provider, claims)
        assert _error(response) is None
        assert response.headers["location"] == "https://sw.test/"
        me = await http.get("/api/v1/auth/me")
        assert me.json()["id"] == str(user.id)
    async with services(oidc_app).sessionmaker() as db:
        assert (await UserRepository(db).get_by_identity("oidc", "sub-ada")).id == user.id  # type: ignore[union-attr]
    # Next time the identity matches even if the email at the provider changed.
    changed = {"sub": "sub-ada", "email": "ada.new@example.com", "email_verified": True}
    async with client_for(oidc_app) as http:
        response = await _sign_in(http, oidc_provider, changed)
        assert _error(response) is None
        assert (await http.get("/api/v1/auth/me")).json()["id"] == str(user.id)


async def test_oidc_rejects_bad_state(oidc_app: FastAPI, oidc_provider: FakeOidcProvider) -> None:
    claims = {"sub": "s", "email": "a@example.com", "email_verified": True}
    async with client_for(oidc_app) as http:
        query = await _start(http)
        code = oidc_provider.authorize(query, claims)
        forged = await http.get(CALLBACK, params={"code": code, "state": "forged"})
        assert _error(forged) == "invalid_state"
        assert oidc_provider.token_requests == 0
        missing = await http.get(CALLBACK, params={"code": code})
        assert _error(missing) == "invalid_state"
    # A state started in another browser is refused.
    async with client_for(oidc_app) as other:
        stolen = await other.get(CALLBACK, params={"code": code, "state": query["state"]})
        assert _error(stolen) == "invalid_state"
    assert oidc_provider.token_requests == 0


async def test_oidc_state_single_use(oidc_app: FastAPI, oidc_provider: FakeOidcProvider) -> None:
    await make_user(oidc_app, "a@example.com")
    claims = {"sub": "s", "email": "a@example.com", "email_verified": True}
    async with client_for(oidc_app) as http:
        query = await _start(http)
        code = oidc_provider.authorize(query, claims)
        ok = await http.get(CALLBACK, params={"code": code, "state": query["state"]})
        assert _error(ok) is None
        again = await http.get(CALLBACK, params={"code": code, "state": query["state"]})
        assert _error(again) == "invalid_state"


async def test_oidc_rejects_unverified_email(
    oidc_app: FastAPI, oidc_provider: FakeOidcProvider
) -> None:
    await make_user(oidc_app, "ada@example.com")
    async with client_for(oidc_app) as http:
        unverified = {"sub": "x", "email": "ada@example.com", "email_verified": False}
        assert _error(await _sign_in(http, oidc_provider, unverified)) == "email_not_verified"
        absent = {"sub": "x", "email": "ada@example.com"}
        assert _error(await _sign_in(http, oidc_provider, absent)) == "email_not_verified"
        assert (await http.get("/api/v1/auth/me")).status_code == 401


async def test_oidc_rejects_bad_token(oidc_app: FastAPI, oidc_provider: FakeOidcProvider) -> None:
    await make_user(oidc_app, "ada@example.com")
    claims = {"sub": "x", "email": "ada@example.com", "email_verified": True}
    async with client_for(oidc_app) as http:
        for bad in ({"nonce": "other"}, {"aud": "someone-else"}, {"iss": "https://evil.test"}):
            oidc_provider.override_claims = bad
            assert _error(await _sign_in(http, oidc_provider, claims)) == "provider_error"
        oidc_provider.override_claims = {"exp": 1}
        assert _error(await _sign_in(http, oidc_provider, claims)) == "provider_error"
        oidc_provider.override_claims = {}
        query = await _start(http)
        wrong_code = await http.get(CALLBACK, params={"code": "nope", "state": query["state"]})
        assert _error(wrong_code) == "provider_error"
        denied = await http.get(
            CALLBACK, params={"error": "access_denied", "state": (await _start(http))["state"]}
        )
        assert _error(denied) == "provider_error"


async def test_oidc_signup_off_by_default(
    oidc_app: FastAPI, oidc_provider: FakeOidcProvider
) -> None:
    claims = {"sub": "new", "email": "new@example.com", "email_verified": True}
    async with client_for(oidc_app) as http:
        assert _error(await _sign_in(http, oidc_provider, claims)) == "no_account"
    async with services(oidc_app).sessionmaker() as db:
        assert await UserRepository(db).get_by_email("new@example.com") is None


async def test_oidc_signup_when_org_allows(
    oidc_app: FastAPI, oidc_provider: FakeOidcProvider
) -> None:
    async with services(oidc_app).sessionmaker() as db:
        orgs = OrgRepository(db)
        open_org = await orgs.add("Open", "open", {"allow_sso_signup": True})
        closed = await orgs.add("Closed", "closed")
        await db.commit()
    claims = {"sub": "new", "email": "new@example.com", "email_verified": True}
    async with client_for(oidc_app) as http:
        assert _error(await _sign_in(http, oidc_provider, claims)) is None
        me = (await http.get("/api/v1/auth/me")).json()
    async with services(oidc_app).sessionmaker() as db:
        orgs = OrgRepository(db)
        user_id = uuid.UUID(me["id"])
        assert (await orgs.get_member(open_org.id, user_id)).role is OrgRole.MEMBER  # type: ignore[union-attr]
        assert await orgs.get_member(closed.id, user_id) is None


async def test_oidc_user_with_totp_gets_second_step(
    oidc_app: FastAPI, oidc_provider: FakeOidcProvider
) -> None:
    user = await make_user(oidc_app, "ada@example.com")
    secret = pyotp.random_base32()
    async with services(oidc_app).sessionmaker() as db:
        row = await db.get(User, user.id)
        row.totp_secret_enc = SecretBox(services(oidc_app).settings.fernet_keys).seal(
            secret.encode()
        )
        row.totp_enabled = True
        await db.commit()
    claims = {"sub": "ada", "email": "ada@example.com", "email_verified": True}
    async with client_for(oidc_app) as http:
        response = await _sign_in(http, oidc_provider, claims)
        assert response.headers["location"] == "https://sw.test/sign-in/totp"
        assert (await http.get("/api/v1/auth/me")).status_code == 401
        done = await http.post(
            "/api/v1/auth/mfa/totp/verify", json={"code": pyotp.TOTP(secret).now()}
        )
        assert done.status_code == 200, done.text
        assert (await http.get("/api/v1/auth/me")).status_code == 200


async def test_oidc_disabled_user_refused(
    oidc_app: FastAPI, oidc_provider: FakeOidcProvider
) -> None:
    user = await make_user(oidc_app, "ada@example.com")
    async with services(oidc_app).sessionmaker() as db:
        row = await db.get(User, user.id)
        row.disabled_at = datetime.now(UTC)
        await db.commit()
    claims = {"sub": "ada", "email": "ada@example.com", "email_verified": True}
    async with client_for(oidc_app) as http:
        assert _error(await _sign_in(http, oidc_provider, claims)) == "no_account"


async def test_oidc_browser_cookie_is_sealed_and_checked(
    oidc_app: FastAPI, oidc_provider: FakeOidcProvider
) -> None:
    await make_user(oidc_app, "sealed@example.com")
    claims = {"sub": "s-sealed", "email": "sealed@example.com", "email_verified": True}
    async with client_for(oidc_app) as http:
        query = await _start(http)
        sealed = http.cookies.get("sw_oidc")
        assert sealed
        # The cookie holds the browser secret encrypted with the server's keys, not in clear.
        secret = services(oidc_app).secret_box.open(sealed.encode()).decode()
        assert secret and secret not in sealed
        # An altered cookie is refused like a missing one.
        http.cookies.set(
            "sw_oidc", sealed[:-4] + "AAAA", domain="sw.test", path="/api/v1/auth/oidc"
        )
        code = oidc_provider.authorize(query, claims)
        altered = await http.get(CALLBACK, params={"code": code, "state": query["state"]})
        assert _error(altered) == "invalid_state"


async def test_oidc_remember_gives_a_persistent_cookie(
    oidc_app: FastAPI, oidc_provider: FakeOidcProvider
) -> None:
    await make_user(oidc_app, "ada@example.com")
    claims = {"sub": "sub-ada", "email": "ada@example.com", "email_verified": True}
    async with client_for(oidc_app) as http:
        plain = await _sign_in(http, oidc_provider, claims)
        start = await http.get("/api/v1/auth/oidc/login", params={"remember": "true"})
        query = {k: v[0] for k, v in parse_qs(urlparse(start.headers["location"]).query).items()}
        code = oidc_provider.authorize(query, claims)
        kept = await http.get(CALLBACK, params={"code": code, "state": query["state"]})
    plain_cookie = next(c for c in plain.headers.get_list("set-cookie") if "sw_session=" in c)
    kept_cookie = next(c for c in kept.headers.get_list("set-cookie") if "sw_session=" in c)
    assert "max-age" not in plain_cookie.lower()
    assert f"Max-Age={30 * 86400}" in kept_cookie
