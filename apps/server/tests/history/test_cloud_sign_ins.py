"""How a project signs in to its clouds: set by a maintainer, used by the scanner."""

import json
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi import FastAPI
from httpx import Response
from joserfc import jwt
from joserfc.jwk import KeySet
from server_support.actors import Actor, client_for, make_actor, services
from server_support.history import Repo, code, read, server
from server_support.scans import agent_token, bearer, stored_scan
from server_support.world import build_project_world
from sqlalchemy import select, text, update

from stackweight_server.cloud_identity.issuer import CloudIdentity
from stackweight_server.cloud_identity.setup import name_of
from stackweight_server.db.models import (
    AuditEvent,
    CloudIdentityKey,
    CloudScan,
    CloudSignIn,
    Project,
)
from stackweight_server.rbac.permissions import AgentKeyScope, ProjectRole, SubjectType
from stackweight_server.repositories.projects import GrantRepository, GrantSpec, ProjectRepository
from stackweight_server.services import cloud_scans
from stackweight_server.settings import Settings

ROLE = {"kind": "aws_role", "role_arn": "arn:aws:iam::123456789012:role/reader"}
KEY = {"kind": "aws_key", "access_key_id": "AKIAEXAMPLEEXAMPLE12"}
SECRET = "not-a-real-key/of+anybody"  # gitleaks:allow
APP = {
    "kind": "azure_app",
    "tenant_id": "11111111-1111-1111-1111-111111111111",
    "client_id": "22222222-2222-2222-2222-222222222222",
    "subscription_id": "33333333-3333-3333-3333-333333333333",
}
GOOGLE = {
    "kind": "google_identity",
    "project_id": "shop-prod",
    "provider": "projects/123456789/locations/global/workloadIdentityPools/stack/providers/shop",
    "service_account": "reader@shop-prod.iam.gserviceaccount.com",
}
ACCOUNT = "aws:123456789012"
ISSUER = "https://sw.test/api/v1/cloud-identity"


def pem(key: Any) -> str:
    kind = serialization.PrivateFormat.PKCS8
    none = serialization.NoEncryption()
    return key.private_bytes(serialization.Encoding.PEM, kind, none).decode()  # type: ignore[no-any-return]


def key_file(**other: Any) -> str:
    file = {
        "type": "service_account",
        "project_id": "shop-prod",
        "private_key_id": "ab" * 20,
        "private_key": pem(rsa.generate_private_key(65537, 2048)),
        "client_email": "reader@shop-prod.iam.gserviceaccount.com",
        "token_uri": "https://somewhere.example/token",
    }
    return json.dumps(file | other)


async def save(
    repo: Repo,
    details: object,
    secret: str | None = None,
    *,
    environment: str = "",
    actor: Actor | None = None,
    project: Project | None = None,
) -> Response:
    body = {"details": details} | ({"secret": secret} if secret is not None else {})
    path = f"/api/v1/projects/{(project or repo.project).id}/cloud-sign-ins"
    asked = f"?environment={environment}" if environment else ""
    return await repo.send("PUT", path + asked, body, actor or repo.world.maintainer)


async def switch_on(repo: Repo, project: Project | None = None) -> None:
    done = await repo.send(
        "PATCH",
        f"/api/v1/projects/{(project or repo.project).id}",
        {"settings": {"cloud_security": {"enabled": True}}},
        repo.world.maintainer,
    )
    assert done.status_code == 200, done.text


async def start(repo: Repo, environment: str = "", project: Project | None = None) -> str:
    path = f"/api/v1/projects/{(project or repo.project).id}/security/scans"
    found = await repo.send("POST", path + (f"?environment={environment}" if environment else ""))
    assert found.status_code == 202, found.text
    return str(found.json()["id"])


class Scanner:
    """A scanner of today."""

    def __init__(self, app: FastAPI, token: str, environment: str = "") -> None:
        self.app, self.token, self.environment = app, token, environment

    async def send(self, method: str, path: str, **kwargs: Any) -> Response:
        async with bearer(self.app, self.token) as http:
            return await http.request(method, f"/api/v1/scanner/{path}", **kwargs)

    async def claim(self, *accounts: str, today: bool = True, new: bool = False) -> Any:
        body = {"accounts": list(accounts), "new": new, "environment": self.environment}
        found = await self.send("POST", "claim" + ("?sign_ins=true" if today else ""), json=body)
        assert found.status_code in (200, 204), found.text
        return found.json() if found.status_code == 200 else None

    async def sign_in(self, scan: str) -> Response:
        return await self.send("POST", f"scans/{scan}/sign-in")


@pytest.fixture
async def on(repo: Repo) -> Repo:
    """The map is on and there is code to lay it over."""
    await repo.commit('resource "aws_s3_bucket" "b" {}\n', run=False)
    await switch_on(repo)
    return repo


async def of_project(repo: Repo, environment: str = "") -> Scanner:
    token = await agent_token(repo.app, repo.project, (AgentKeyScope.SECURITY_SCAN,))
    scanner = Scanner(repo.app, token, environment)
    assert await scanner.claim(new=True) is None
    return scanner


async def of_all(repo: Repo) -> Scanner:
    boss = await make_actor(repo.app, is_superadmin=True)
    async with client_for(repo.app, boss) as http:
        made = await http.post("/api/v1/admin/scanner-keys", json={"name": "homelab"})
    assert made.status_code == 201, made.text
    scanner = Scanner(repo.app, made.json()["token"])
    await scanner.claim(new=True)
    return scanner


async def another(repo: Repo) -> Project:
    """A second project of the same people, with the map on."""
    async with services(repo.app).sessionmaker() as db:
        project = await ProjectRepository(db).add(repo.world.org.id, "Web", "web")
        assert repo.world.maintainer and repo.world.editor
        roles = (
            (repo.world.maintainer, ProjectRole.MAINTAINER),
            (repo.world.editor, ProjectRole.EDITOR),
        )
        specs = [GrantSpec(SubjectType.USER, a.id, role) for a, role in roles]
        await GrantRepository(db).replace(project.id, specs)
        await db.commit()
    await stored_scan(repo.app, project, read(repo.tmp, code(server())))
    await switch_on(repo, project)
    return project


# -- what a maintainer sets -----------------------------------------------------------------------


@pytest.mark.parametrize("details", [ROLE, APP, GOOGLE])
async def test_a_way_without_a_key_is_kept_and_shown(repo: Repo, details: dict[str, str]) -> None:
    saved = await save(repo, details)
    assert saved.status_code == 200, saved.text
    found = await repo.get("cloud-sign-ins", repo.world.maintainer)
    assert [s["details"] for s in found["sign_ins"]] == [details]
    assert (found["issuer"], found["oidc_problem"]) == (ISSUER, None)
    assert found["subject"] == f"project:{repo.project.id}"
    assert found["sign_ins"][0]["last_used_at"] is None


async def test_the_commands_name_this_project_and_nothing_else(repo: Repo) -> None:
    asked = "cloud-sign-ins?environment=prod"
    found = await repo.get(asked, repo.world.maintainer)
    subject = f"project:{repo.project.id}:prod"
    assert found["subject"] == subject
    for text_ in found["commands"].values():
        assert subject in text_
        assert name_of(subject) in text_
        assert ISSUER.removeprefix("https://") in text_
        checked = subprocess.run(["bash", "-n"], input=text_, text=True, check=False, timeout=10)
        assert checked.returncode == 0


@pytest.mark.parametrize("who", ["viewer", "editor", "stranger", "anonymous"])
async def test_only_maintainers_see_and_change_them(repo: Repo, who: str) -> None:
    actor = repo.world.actor(who)
    async with client_for(repo.app, actor) as http:
        read = await http.get(repo.url("cloud-sign-ins"))
        put = await http.put(repo.url("cloud-sign-ins"), json={"details": ROLE})
        gone = await http.delete(repo.url("cloud-sign-ins/aws"))
    assert {read.status_code, put.status_code, gone.status_code} <= {401, 403, 404}


async def test_no_key_of_the_api_can_see_or_change_them(repo: Repo) -> None:
    scopes = (AgentKeyScope.SCAN_SUBMIT, AgentKeyScope.SECURITY_SCAN)
    async with bearer(repo.app, await agent_token(repo.app, repo.project, scopes)) as http:
        assert (await http.get(repo.url("cloud-sign-ins"))).status_code in (401, 403)
        put = await http.put(repo.url("cloud-sign-ins"), json={"details": ROLE})
        assert put.status_code in (401, 403)


async def test_a_key_is_sealed_and_never_shown(repo: Repo) -> None:
    file = key_file()
    private = json.loads(file)["private_key"]
    answers = [
        await save(repo, KEY, f" {SECRET}\n"),
        await save(repo, APP | {"kind": "azure_secret"}, SECRET),
        await save(repo, {"kind": "google_key_file"}, file),
    ]
    assert [a.status_code for a in answers] == [200] * 3, answers[2].text
    shown = json.dumps(await repo.get("cloud-sign-ins", repo.world.maintainer))
    everything = shown + "".join(a.text for a in answers)
    async with services(repo.app).sessionmaker() as db:
        rows = list(await db.scalars(select(CloudSignIn).order_by(CloudSignIn.cloud)))
        logged = [json.dumps(e.data) for e in await db.scalars(select(AuditEvent))]
    for text_ in (everything, *logged, *(json.dumps(r.details) for r in rows)):
        assert SECRET not in text_
        assert private[40:80] not in text_
    box = services(repo.app).secret_box
    opened = [box.open(r.secret_enc or b"").decode() for r in rows]
    assert opened == [SECRET, SECRET, private]
    assert not [r for r in rows if SECRET.encode() in (r.secret_enc or b"")]
    google = next(r.details for r in rows if r.cloud == "gcp")
    assert (google["project_id"], google["key_id"]) == ("shop-prod", "ab" * 20)
    assert "token_uri" not in google


async def test_a_key_stays_only_for_the_same_key(repo: Repo) -> None:
    assert (await save(repo, KEY)).json()["code"] == "key_required"
    assert (await save(repo, KEY, SECRET)).status_code == 200
    assert (await save(repo, KEY)).status_code == 200
    other = KEY | {"access_key_id": "AKIAEXAMPLEEXAMPLE99"}
    assert (await save(repo, other)).json()["code"] == "key_required"


@pytest.mark.parametrize(
    ("details", "secret", "code"),
    [
        (KEY, "two words", "not_a_key"),
        (ROLE, SECRET, "no_key_wanted"),
        ({"kind": "google_key_file"}, "{}", "not_a_key_file"),
        ({"kind": "google_key_file"}, "[]", "not_a_key_file"),
        ({"kind": "google_key_file"}, "no json " + SECRET, "not_a_key_file"),
        ({"kind": "google_key_file"}, key_file(type="authorized_user"), "not_a_key_file"),
        ({"kind": "google_key_file"}, key_file(private_key="-----BEGIN"), "not_a_key_file"),
        (
            {"kind": "google_key_file"},
            key_file(private_key=pem(ec.generate_private_key(ec.SECP256R1()))),
            "not_a_key_file",
        ),
    ],
)
async def test_what_is_no_key_is_refused_without_repeating_it(
    repo: Repo, details: dict[str, str], secret: str, code: str
) -> None:
    refused = await save(repo, details, secret)
    assert (refused.status_code, refused.json()["code"]) == (422, code)
    assert SECRET not in refused.text


@pytest.mark.parametrize(
    "details",
    [
        ROLE | {"role_arn": "arn:aws:iam::123456789012:user/reader"},
        KEY | {"access_key_id": "ASIAEXAMPLEEXAMPLE12"},
        GOOGLE | {"provider": "https://elsewhere.example"},
        APP | {"tenant_id": "../else"},
        ROLE | {"more": "1"},
    ],
)
async def test_details_that_name_something_else_are_refused(
    repo: Repo, details: dict[str, str]
) -> None:
    refused = await save(repo, details, SECRET)
    assert refused.status_code == 422
    assert SECRET not in refused.text


async def test_an_environment_has_its_own(repo: Repo) -> None:
    assert (await save(repo, ROLE)).status_code == 200
    prod = ROLE | {"role_arn": "arn:aws:iam::210987654321:role/reader"}
    assert (await save(repo, prod, environment="Prod")).status_code == 200
    for environment, details in (("", ROLE), ("prod", prod)):
        asked = f"cloud-sign-ins?environment={environment}" if environment else "cloud-sign-ins"
        found = await repo.get(asked, repo.world.maintainer)
        assert [s["details"] for s in found["sign_ins"]] == [details]
    refused = await save(repo, ROLE, environment="a" * 81)
    assert refused.json()["code"] == "environment_not_usable"


async def test_one_is_replaced_and_forgotten(repo: Repo) -> None:
    await save(repo, KEY, SECRET)
    await save(repo, ROLE)
    async with services(repo.app).sessionmaker() as db:
        rows = list(await db.scalars(select(CloudSignIn)))
    assert [(r.details["kind"], r.secret_enc) for r in rows] == [("aws_role", None)]
    for _ in range(2):
        gone = await repo.send("DELETE", "cloud-sign-ins/aws", None, repo.world.maintainer)
        assert gone.status_code == 204
    assert (await repo.get("cloud-sign-ins", repo.world.maintainer))["sign_ins"] == []


# -- the server as an issuer ----------------------------------------------------------------------


async def test_a_cloud_can_check_a_token_with_what_it_reads(repo: Repo) -> None:
    await save(repo, ROLE)
    async with client_for(repo.app) as http:
        about = (await http.get(f"{ISSUER}/.well-known/openid-configuration")).json()
        keys = await http.get(about["jwks_uri"])
    assert (about["issuer"], about["id_token_signing_alg_values_supported"]) == (ISSUER, ["RS256"])
    assert "max-age" in keys.headers["Cache-Control"]
    (public,) = keys.json()["keys"]
    assert set(public) == {"kty", "use", "alg", "kid", "n", "e"}
    svc = services(repo.app)
    async with svc.sessionmaker() as db:
        token = await CloudIdentity(db, svc.secret_box, svc.settings).token("project:x", "aud")
    read = jwt.decode(token, KeySet.import_key_set(keys.json()), algorithms=["RS256"])
    assert read.header["kid"] == public["kid"]
    now = datetime.now(UTC).timestamp()
    assert (read.claims["iss"], read.claims["sub"], read.claims["aud"]) == (
        ISSUER,
        "project:x",
        "aud",
    )
    assert now < read.claims["exp"] <= now + 20 * 60 + 1


async def test_there_is_a_key_as_soon_as_somebody_sees_the_commands(repo: Repo) -> None:
    async with client_for(repo.app) as http:
        assert (await http.get(f"{ISSUER}/keys")).json() == {"keys": []}
        await repo.get("cloud-sign-ins", repo.world.maintainer)
        assert len((await http.get(f"{ISSUER}/keys")).json()["keys"]) == 1


async def test_a_new_key_is_shown_a_day_before_it_signs(repo: Repo) -> None:
    svc = services(repo.app)

    async def kid_and_shown() -> tuple[str, list[str]]:
        async with svc.sessionmaker() as db:
            identity = CloudIdentity(db, svc.secret_box, svc.settings)
            token = await identity.token("project:x", "aud")
            shown = [k["kid"] for k in await identity.published()]
            await db.commit()
        return jwt.decode(token, KeySet.import_key_set({"keys": all_keys}), ["RS256"]).header[
            "kid"
        ], shown

    async def older(by: timedelta) -> None:
        async with svc.sessionmaker() as db:
            await db.execute(
                update(CloudIdentityKey).values(created_at=CloudIdentityKey.created_at - by)
            )
            await db.commit()

    async def read_keys() -> None:
        async with svc.sessionmaker() as db:
            identity = CloudIdentity(db, svc.secret_box, svc.settings)
            await identity.ready()
            all_keys.extend(k for k in await identity.published() if k not in all_keys)
            await db.commit()

    all_keys: list[dict[str, Any]] = []
    await read_keys()
    first, _ = await kid_and_shown()
    await older(timedelta(days=91))
    await read_keys()
    kid, shown = await kid_and_shown()
    assert (kid, len(shown)) == (first, 2)
    await older(timedelta(days=1, minutes=1))
    kid, shown = await kid_and_shown()
    assert kid != first
    assert len(shown) == 2
    await older(timedelta(days=1))
    kid, shown = await kid_and_shown()
    assert shown == [kid]


@pytest.mark.parametrize(
    ("url", "problem"),
    [
        ("https://prices.example.com", None),
        ("https://prices.example.com/", None),
        ("http://prices.example.com", "HTTPS"),
        ("https://prices.example.com:8443", "port"),
        ("https://192.168.1.4", "inside"),
        ("https://prices.lan", "inside"),
        ("https://localhost", "inside"),
        ("https://prices", "inside"),
    ],
)
def test_what_a_cloud_can_not_trust_is_said(
    settings: Settings, url: str, problem: str | None
) -> None:
    changed = Settings.model_validate(settings.model_dump() | {"public_base_url": url})
    identity = CloudIdentity(None, None, changed)  # type: ignore[arg-type]
    assert (problem is None) == (identity.problem is None)
    assert problem is None or problem in (identity.problem or "")


class TestInside:
    """A server that no cloud can reach."""

    @pytest.fixture
    def settings_overrides(self) -> dict[str, object]:
        return {"public_base_url": "http://192.168.1.4:8000", "eval_processes": False}

    async def test_it_takes_keys_only(self, app: FastAPI) -> None:
        world = await build_project_world(app)
        assert world.project
        path = f"/api/v1/projects/{world.project.id}/cloud-sign-ins"
        async with client_for(app, world.maintainer) as http:
            http.headers["Origin"] = "http://192.168.1.4:8000"
            refused = await http.put(path, json={"details": ROLE})
            assert refused.json()["code"] == "issuer_not_public"
            taken = await http.put(path, json={"details": KEY, "secret": SECRET})
            assert taken.status_code == 200, taken.text
            assert "HTTPS" in (await http.get(path)).json()["oidc_problem"]
            assert (await http.get("/api/v1/cloud-identity/keys")).status_code == 404


# -- a scan ---------------------------------------------------------------------------------------


async def test_a_scan_gets_a_token_for_its_project_only(on: Repo) -> None:
    await save(on, ROLE)
    scanner = await of_project(on)
    asked = await start(on)
    taken = await scanner.claim()
    assert (taken["id"], taken["sign_ins"], taken["own"]) == (asked, ["aws"], True)
    given = await scanner.sign_in(asked)
    assert given.status_code == 200, given.text
    assert given.headers["Cache-Control"] == "no-store"
    (one,) = given.json()
    assert one["details"] == ROLE
    async with client_for(on.app) as http:
        keys = (await http.get("/api/v1/cloud-identity/keys")).json()
    claims = jwt.decode(one["secret"], KeySet.import_key_set(keys), algorithms=["RS256"]).claims
    assert claims["sub"] == f"project:{on.project.id}"
    assert claims["aud"] == "sts.amazonaws.com"
    assert (await scanner.sign_in(asked)).status_code == 200  # a newer token
    async with services(on.app).sessionmaker() as db:
        used = [e for e in await db.scalars(select(AuditEvent)) if e.action == "cloud_sign_in.used"]
        scan = await db.scalar(select(CloudScan))
    assert len(used) == 1
    assert scan is not None
    assert scan.accounts == [ACCOUNT]
    assert (await on.get("security"))["signed_in"] == ["aws"]


async def test_a_stored_key_reaches_the_scanner_only(on: Repo) -> None:
    await save(on, KEY, SECRET)
    scanner, other = await of_project(on), await of_project(on)
    asked = await start(on)
    assert (await scanner.sign_in(asked)).status_code == 409  # it waits
    await scanner.claim()
    assert (await other.sign_in(asked)).status_code == 409  # somebody else has it
    assert (await scanner.sign_in(asked)).json()[0]["secret"] == SECRET
    failed = await scanner.send("POST", f"scans/{asked}/failed", json={"error": "No"})
    assert failed.status_code == 204, failed.text
    assert (await scanner.sign_in(asked)).status_code == 409  # it is over


async def test_a_person_can_not_ask_for_it(on: Repo) -> None:
    await save(on, KEY, SECRET)
    await of_project(on)
    asked = await start(on)
    done = await on.send(
        "POST", f"/api/v1/scanner/scans/{asked}/sign-in", None, on.world.maintainer
    )
    assert done.status_code == 403


async def test_a_key_that_can_not_be_opened_says_what_to_do(on: Repo) -> None:
    await save(on, KEY, SECRET)
    async with services(on.app).sessionmaker() as db:
        await db.execute(update(CloudSignIn).values(secret_enc=b"other"))
        await db.commit()
    scanner = await of_project(on)
    asked = await start(on)
    await scanner.claim()
    refused = await scanner.sign_in(asked)
    assert (refused.status_code, refused.json()["code"]) == (409, "sign_in_not_readable")
    await on.send("DELETE", "cloud-sign-ins/aws", None, on.world.maintainer)
    assert (await scanner.sign_in(asked)).json()["code"] == "no_sign_in"


async def test_an_older_scanner_leaves_it_and_says_so(on: Repo) -> None:
    await save(on, ROLE)
    scanner = await of_project(on)
    await start(on)
    assert await scanner.claim(today=False) is None
    assert "newer scanner" in (await on.get("security"))["scan"]["step"]


async def test_the_general_scanner_reads_an_environment_with_a_sign_in(on: Repo) -> None:
    scanner = await of_project(on)
    refused = await on.send("POST", "security/scans?environment=prod")
    assert refused.status_code == 409
    await save(on, ROLE, environment="prod")
    asked = await start(on, "prod")
    taken = await scanner.claim("aws:999999999999")
    assert (taken["id"], taken["own"]) == (asked, False)
    async with services(on.app).sessionmaker() as db:
        scan = await db.get(CloudScan, uuid.UUID(asked))
    assert scan is not None
    assert scan.accounts == [ACCOUNT]


async def test_a_scanner_of_one_environment_does_not_take_another(on: Repo) -> None:
    for environment in ("prod", "test"):
        await save(on, ROLE, environment=environment)
    scanner = await of_project(on, "test")
    refused = await on.send("POST", "security/scans?environment=prod")
    assert refused.status_code == 409
    general = await of_project(on)
    asked = await start(on, "prod")
    assert await scanner.claim() is None
    assert (await general.claim())["id"] == asked


async def test_two_scans_of_an_account_do_not_run_at_once(on: Repo) -> None:
    web = await another(on)
    await save(on, ROLE)
    await save(on, ROLE, project=web)
    other = ROLE | {"role_arn": "arn:aws:iam::210987654321:role/reader"}
    scanner = await of_all(on)
    first = await start(on)
    second = await start(on, project=web)
    assert (await scanner.claim())["id"] == first
    assert await scanner.claim() is None
    await save(on, other, project=web)
    assert (await scanner.claim())["id"] == second


# -- one key for every project --------------------------------------------------------------------


async def test_a_key_for_every_project_reads_with_their_sign_ins_only(on: Repo) -> None:
    web = await another(on)
    scanner = await of_all(on)
    assert await scanner.claim(ACCOUNT, new=True) is None
    refused = await on.send("POST", "security/scans")
    assert refused.status_code == 409  # nobody reads this project yet
    await save(on, ROLE)
    asked = await start(on)
    taken = await scanner.claim("aws:999999999999")
    assert (taken["id"], taken["sign_ins"], taken["own"]) == (asked, ["aws"], False)
    assert (await scanner.sign_in(asked)).status_code == 200
    step = await scanner.send("POST", f"scans/{asked}/progress", json={"step": "x", "done": 5})
    assert step.json()["go_on"]
    assert not (await on.get(f"/api/v1/projects/{web.id}/security", on.world.editor))[
        "scanner_connected"
    ]
    again = await of_all(on)
    assert (await again.sign_in(asked)).status_code == 404  # another key took it


async def test_a_scan_lost_by_that_scanner_goes_round_again(on: Repo) -> None:
    await save(on, ROLE)
    scanner = await of_all(on)
    asked = await start(on)
    assert (await scanner.claim())["id"] == asked
    assert (await scanner.claim(new=True))["id"] == asked


async def test_that_key_can_do_nothing_else(on: Repo) -> None:
    scanner = await of_all(on)
    async with bearer(on.app, scanner.token) as http:
        for path in ("/api/v1/projects", on.url("security"), "/api/v1/admin/scanner-keys"):
            assert (await http.get(path)).status_code in (401, 403, 404), path


async def test_the_admin_sees_and_revokes_it(on: Repo) -> None:
    await save(on, ROLE)
    scanner = await of_all(on)
    boss = await make_actor(on.app, is_superadmin=True)
    async with client_for(on.app, boss) as http:
        (key,) = (await http.get("/api/v1/admin/scanner-keys")).json()
        assert key["scopes"] == ["security.scan"]
        assert scanner.token not in json.dumps(key)
        assert (await http.delete(f"/api/v1/admin/scanner-keys/{key['id']}")).status_code == 204
        gone = await http.delete(f"/api/v1/admin/scanner-keys/{uuid.uuid4()}")
        assert gone.status_code == 404
    found = await scanner.send("POST", "claim", json={"accounts": [], "new": False})
    assert found.status_code == 401
    async with client_for(on.app, on.world.owner) as http:
        assert (await http.get("/api/v1/admin/scanner-keys")).status_code == 403
        made = await http.post("/api/v1/admin/scanner-keys", json={"name": "x"})
        assert made.status_code == 403


async def test_a_key_of_a_project_is_no_key_for_every_project(on: Repo) -> None:
    await of_project(on)
    boss = await make_actor(on.app, is_superadmin=True)
    async with services(on.app).sessionmaker() as db:
        kept = (await db.execute(text("SELECT id FROM agent_keys LIMIT 1"))).scalar_one()
    async with client_for(on.app, boss) as http:
        assert (await http.get("/api/v1/admin/scanner-keys")).json() == []
        assert (await http.delete(f"/api/v1/admin/scanner-keys/{kept}")).status_code == 404


def test_the_words_for_no_scanner_name_the_environment() -> None:
    assert "prod" in cloud_scans.NO_SCANNER_FOR.format("prod")
