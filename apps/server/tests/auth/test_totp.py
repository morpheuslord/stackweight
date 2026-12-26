from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pyotp
import time_machine
from fastapi import FastAPI
from server_support.actors import client_for, make_actor, make_user, services, sign_in

from stackweight_server.auth.crypto import SecretBox
from stackweight_server.db.models import User
from stackweight_server.rbac.permissions import OrgRole
from stackweight_server.repositories.orgs import OrgRepository

PASSWORD = "correct horse battery staple"


def _secret(uri: str) -> str:
    return parse_qs(urlparse(uri).query)["secret"][0]


async def _enrol(app: FastAPI, http) -> tuple[str, list[str]]:  # type: ignore[no-untyped-def]
    setup = await http.post("/api/v1/auth/mfa/totp/setup")
    assert setup.status_code == 200, setup.text
    body = setup.json()
    secret = _secret(body["secret_uri"])
    assert body["secret_uri"].startswith("otpauth://totp/Stackweight:")
    confirm = await http.post(
        "/api/v1/auth/mfa/totp/confirm", json={"code": pyotp.TOTP(secret).now()}
    )
    assert confirm.status_code == 200, confirm.text
    http.headers["X-CSRF-Token"] = confirm.json()["csrf_token"]
    return secret, body["recovery_codes"]


def test_secret_box_round_trip_and_rotation() -> None:
    from cryptography.fernet import Fernet

    old, new = Fernet.generate_key(), Fernet.generate_key()
    sealed = SecretBox([old]).seal(b"totp-secret")
    assert b"totp-secret" not in sealed
    rotated = SecretBox([new, old])
    assert rotated.open(sealed) == b"totp-secret"
    assert SecretBox([new]).open(rotated.seal(b"x")) == b"x"


async def test_totp_enrol_and_verify(app: FastAPI) -> None:
    actor = await make_actor(app)
    async with client_for(app, actor) as http:
        wrong = await http.post("/api/v1/auth/mfa/totp/confirm", json={"code": "000000"})
        assert wrong.status_code == 400  # nothing to confirm yet
        secret, codes = await _enrol(app, http)
        assert len(codes) == 10 and len(set(codes)) == 10
        again = await http.post("/api/v1/auth/mfa/totp/setup")
        assert again.status_code == 409
        me = await http.get("/api/v1/auth/me")
        assert me.json()["totp_enabled"] is True
    async with services(app).sessionmaker() as db:
        user = await db.get(User, actor.id)
        assert user.totp_secret_enc is not None
        assert secret.encode() not in user.totp_secret_enc


async def test_confirm_rejects_wrong_code(app: FastAPI) -> None:
    actor = await make_actor(app)
    async with client_for(app, actor) as http:
        await http.post("/api/v1/auth/mfa/totp/setup")
        wrong = await http.post("/api/v1/auth/mfa/totp/confirm", json={"code": "12345x"})
        assert wrong.status_code == 422
        wrong = await http.post("/api/v1/auth/mfa/totp/confirm", json={"code": "000000"})
        assert wrong.status_code == 400
        assert (await http.get("/api/v1/auth/me")).json()["totp_enabled"] is False


async def _login(http, email: str, password: str = PASSWORD):  # type: ignore[no-untyped-def]
    return await http.post("/api/v1/auth/login", json={"email": email, "password": password})


async def test_mfa_required_login_flow(app: FastAPI) -> None:
    user = await make_user(app, "ada@example.com", password=PASSWORD)
    actor = await sign_in(app, user)
    async with client_for(app, actor) as http:
        secret, _ = await _enrol(app, http)
    # The enrolment code's time step is spent; sign in one step later.
    with time_machine.travel(datetime.now(UTC) + timedelta(minutes=2), tick=False):
        async with client_for(app) as http:
            first = await _login(http, "ada@example.com")
            assert first.status_code == 200
            challenge = first.json()
            assert challenge["mfa_required"] is True
            assert "set-cookie" not in first.headers
            assert (await http.get("/api/v1/auth/me")).status_code == 401
            bad = await http.post(
                "/api/v1/auth/mfa/totp/verify",
                json={"mfa_token": challenge["mfa_token"], "code": "000000"},
            )
            assert bad.status_code == 401
            good = await http.post(
                "/api/v1/auth/mfa/totp/verify",
                json={"mfa_token": challenge["mfa_token"], "code": pyotp.TOTP(secret).now()},
            )
            assert good.status_code == 200, good.text
            assert good.json()["user"]["email"] == "ada@example.com"
            assert (await http.get("/api/v1/auth/me")).status_code == 200
            reused = await http.post(
                "/api/v1/auth/mfa/totp/verify",
                json={"mfa_token": challenge["mfa_token"], "code": pyotp.TOTP(secret).now()},
            )
            assert reused.status_code == 401


async def test_totp_code_cannot_be_replayed(app: FastAPI) -> None:
    user = await make_user(app, "ada@example.com", password=PASSWORD)
    async with client_for(app, await sign_in(app, user)) as http:
        secret, _ = await _enrol(app, http)
    with time_machine.travel(datetime.now(UTC) + timedelta(minutes=2), tick=False):
        code = pyotp.TOTP(secret).now()
        async with client_for(app) as http:
            token = (await _login(http, "ada@example.com")).json()["mfa_token"]
            ok = await http.post(
                "/api/v1/auth/mfa/totp/verify", json={"mfa_token": token, "code": code}
            )
            assert ok.status_code == 200
        async with client_for(app) as http:
            token = (await _login(http, "ada@example.com")).json()["mfa_token"]
            replay = await http.post(
                "/api/v1/auth/mfa/totp/verify", json={"mfa_token": token, "code": code}
            )
            assert replay.status_code == 401


async def test_mfa_attempts_limited_per_token(app: FastAPI) -> None:
    user = await make_user(app, "ada@example.com", password=PASSWORD)
    async with client_for(app, await sign_in(app, user)) as http:
        secret, _ = await _enrol(app, http)
    async with client_for(app) as http:
        token = (await _login(http, "ada@example.com")).json()["mfa_token"]
        for _ in range(5):
            r = await http.post(
                "/api/v1/auth/mfa/totp/verify", json={"mfa_token": token, "code": "000000"}
            )
            assert r.status_code == 401
        late = await http.post(
            "/api/v1/auth/mfa/totp/verify",
            json={"mfa_token": token, "code": pyotp.TOTP(secret).now()},
        )
        assert late.status_code in {401, 429}
        assert (await http.get("/api/v1/auth/me")).status_code == 401


async def test_recovery_code_single_use(app: FastAPI) -> None:
    user = await make_user(app, "ada@example.com", password=PASSWORD)
    async with client_for(app, await sign_in(app, user)) as http:
        _, codes = await _enrol(app, http)
    for expected in (200, 401):
        async with client_for(app) as http:
            token = (await _login(http, "ada@example.com")).json()["mfa_token"]
            response = await http.post(
                "/api/v1/auth/mfa/totp/verify",
                json={"mfa_token": token, "code": f"  {codes[0].upper()} "},
            )
            assert response.status_code == expected


async def test_disable_totp_needs_a_valid_code(app: FastAPI) -> None:
    actor = await make_actor(app)
    async with client_for(app, actor) as http:
        secret, _ = await _enrol(app, http)
        wrong = await http.request("DELETE", "/api/v1/auth/mfa/totp", json={"code": "000000"})
        assert wrong.status_code == 400
        with time_machine.travel(datetime.now(UTC) + timedelta(minutes=3), tick=False):
            ok = await http.request(
                "DELETE", "/api/v1/auth/mfa/totp", json={"code": pyotp.TOTP(secret).now()}
            )
        assert ok.status_code == 204
        assert (await http.get("/api/v1/auth/me")).json()["totp_enabled"] is False


async def test_org_require_mfa_blocks_unenrolled_user(app: FastAPI) -> None:
    user = await make_user(app, "ada@example.com", password=PASSWORD)
    async with services(app).sessionmaker() as db:
        orgs = OrgRepository(db)
        strict = await orgs.add("Strict", "strict", {"require_mfa": True})
        await orgs.add_member(strict.id, user.id, OrgRole.MEMBER)
        await db.commit()
    async with client_for(app) as http:
        login = await _login(http, "ada@example.com")
        assert login.status_code == 200
        body = login.json()
        assert body["mfa_enrolment_required"] is True
        http.headers["X-CSRF-Token"] = body["csrf_token"]
        assert (await http.get("/api/v1/auth/me")).status_code == 200
        blocked = await http.post(
            "/api/v1/auth/password",
            json={"current_password": PASSWORD, "new_password": "another long secret"},
        )
        assert blocked.status_code == 403
        assert blocked.json()["code"] == "mfa_enrolment_required"
        await _enrol(app, http)
        allowed = await http.post(
            "/api/v1/auth/password",
            json={"current_password": PASSWORD, "new_password": "another long secret"},
        )
        assert allowed.status_code == 200


async def test_an_org_that_starts_to_require_mfa_leads_signed_in_users_to_the_set_up(
    app: FastAPI,
) -> None:
    user = await make_user(app, "ada@example.com", password=PASSWORD)
    async with services(app).sessionmaker() as db:
        orgs = OrgRepository(db)
        org = await orgs.add("Easy", "easy", {})
        await orgs.add_member(org.id, user.id, OrgRole.OWNER)
        await db.commit()
        easy = org.id
    async with client_for(app) as http:
        login = await _login(http, "ada@example.com")
        http.headers["X-CSRF-Token"] = login.json()["csrf_token"]
        assert (await http.get("/api/v1/auth/me")).json()["mfa_enrolment_required"] is False
        changed = await http.patch(f"/api/v1/orgs/{easy}", json={"settings": {"require_mfa": True}})
        assert changed.status_code == 200, changed.text
        assert (await http.get("/api/v1/auth/me")).json()["mfa_enrolment_required"] is True
        assert (await http.get(f"/api/v1/orgs/{easy}")).status_code == 403
        await _enrol(app, http)
        assert (await http.get("/api/v1/auth/me")).json()["mfa_enrolment_required"] is False
        assert (await http.get(f"/api/v1/orgs/{easy}")).status_code == 200
