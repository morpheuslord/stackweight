"""Pushing versions: one after the other, all or nothing, and what is refused."""

import asyncio
import json
import uuid
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.history import LOAD, Repo, code, read, run_jobs, server, system
from server_support.scans import agent_token, bearer, gzip_json, queued, zip_bytes
from sqlalchemy import func, select

from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight_server.db.models import AuditEvent, Branch, DefinitionSetVersion, Project, Scan
from stackweight_server.history.bundle import Bundle
from stackweight_server.jobs.runtime import upload_path
from stackweight_server.rbac.permissions import AgentKeyScope


async def _setting(repo: Repo, **values: object) -> None:
    async with services(repo.app).sessionmaker() as db:
        project = await db.get(Project, repo.project.id)
        assert project is not None
        project.settings = {**(project.settings or {}), **values}
        await db.commit()


async def test_pushes_follow_one_another(repo: Repo) -> None:
    first = await repo.commit(code(server()), message="Start")
    assert first["parents"] == []
    assert first["branch"] == "main"
    assert len(first["short_id"]) == 7
    assert first["message"] == "Start"
    second = await repo.commit(
        code(server(size="t3.small")), parent=first["short_id"], message="Bigger"
    )
    assert second["parents"] == [first["id"]]
    shown = await repo.get(f"/api/v1/scans/{second['id']}")
    assert Decimal(shown["total_usd"]) == Decimal("14.6")
    assert shown["counts"] == {"added": 0, "changed": 1, "removed": 0, "resources": 1}
    assert shown["author"] == {"name": "ci", "kind": "agent"}
    assert [d["name"] for d in shown["deployments"]] == ["base"]


async def test_a_push_that_does_not_follow_the_newest_is_refused(repo: Repo) -> None:
    first = await repo.commit(code(server()))
    second = await repo.commit(code(server(size="t3.small")), parent=first["short_id"])
    late = await repo.push(code(server(size="t3.medium")), parent=first["short_id"])
    assert late.status_code == 409
    assert late.json()["code"] == "not_latest"
    assert late.json()["head"] == second["short_id"]
    unknown = await repo.push(code(server(size="t3.medium")), parent="abcdef1")
    assert unknown.json()["code"] == "not_latest"
    async with services(repo.app).sessionmaker() as db:
        assert await db.scalar(select(func.count()).select_from(Scan)) == 2
        project = await db.get(Project, repo.project.id)
        assert project is not None
        assert project.scan_count == 2  # a refused push uses up no number


async def test_the_same_push_twice_makes_one_scan(repo: Repo) -> None:
    stack = read(repo.tmp, code(server()))
    first = await repo.commit(stack, message="Start")
    again = await repo.push(stack, message="Start")
    assert again.status_code == 202
    assert again.json()["id"] == first["id"]
    assert await run_jobs(repo.app) == []
    # Also when the answer to the second push of two got lost, and its parent is not the head.
    second = await repo.commit(code(server(size="t3.small")), parent=first["short_id"])
    assert second["number"] == 2


async def test_two_pushes_at_once_do_not_both_follow_the_same_scan(repo: Repo) -> None:
    first = await repo.commit(code(server()))
    answers = await asyncio.gather(
        *(
            repo.push(code(server(size=size)), parent=first["short_id"])
            for size in ("t3.small", "t3.medium")
        )
    )
    assert sorted(a.status_code for a in answers) == [202, 409]


async def test_a_new_history_has_its_own_branch(repo: Repo) -> None:
    first = await repo.commit(code(server()))
    fresh = await repo.commit(code(server("other")), branch="rewrite", new_history=True)
    assert fresh["parents"] == []
    assert fresh["branch"] == "rewrite"
    taken = await repo.push(code(server()), branch="rewrite", new_history=True)
    assert (taken.status_code, taken.json()["code"]) == (409, "branch_exists")
    parent = await repo.push(code(server()), branch="b", new_history=True, parent=first["short_id"])
    assert parent.status_code == 422
    bad = await repo.push(code(server()), branch="../up", new_history=True)
    assert (bad.status_code, bad.json()["code"]) == (422, "bad_name")
    missing = await repo.push(code(server()), branch="nowhere")
    assert (missing.status_code, missing.json()["code"]) == (404, "branch_not_found")


async def test_a_refused_new_history_leaves_no_branch(repo: Repo) -> None:
    refused = await repo.push(
        code(server()), branch="x", new_history=True, load_yaml="version: 1\nactions: 3\n"
    )
    assert refused.status_code == 422
    assert refused.json()["code"] == "invalid_definitions"
    async with services(repo.app).sessionmaker() as db:
        assert list((await db.execute(select(Branch.name))).scalars()) == ["main"]
        assert await db.scalar(select(func.count()).select_from(Scan)) == 0


async def test_a_push_brings_its_load_definition(repo: Repo) -> None:
    first = await repo.commit(code(server()), load_yaml=LOAD, message="With load")
    shown = await repo.get(f"/api/v1/scans/{first['id']}")
    assert shown["holds_users"] > 0
    await repo.commit(code(server(size="t3.small")), load_yaml=LOAD)
    async with services(repo.app).sessionmaker() as db:
        versions = list((await db.execute(select(DefinitionSetVersion))).scalars())
    assert [(v.version, v.message, v.shared) for v in versions] == [(1, "With load", True)]


async def test_a_load_definition_that_is_too_large_is_refused(repo: Repo) -> None:
    services(repo.app).settings.max_definitions_bytes = 1024
    refused = await repo.push(code(server()), load_yaml=LOAD + "# x" * 1000)
    assert (refused.status_code, refused.json()["code"]) == (413, "payload_too_large")


async def test_code_is_refused_unless_the_project_accepts_it(repo: Repo) -> None:
    files = {"infra/main.tf": code(server())}
    refused = await repo.push(files["infra/main.tf"], files=files)
    assert (refused.status_code, refused.json()["code"]) == (403, "code_not_accepted")
    await _setting(repo, accept_agent_code=True)
    scan = await repo.commit(files["infra/main.tf"], files=files)
    path = upload_path(services(repo.app).settings, scan["id"])
    assert path.is_file()
    assert not list(path.parent.glob("*.part"))
    sources = await repo.get(f"/api/v1/scans/{scan['id']}/files", repo.world.editor)
    assert "infra/main.tf" in json.dumps(sources)


async def test_unsafe_and_oversized_code_is_refused(repo: Repo) -> None:
    await _setting(repo, accept_agent_code=True)
    for path in ("../../etc/passwd", "/etc/passwd", "a/../../b.tf"):
        refused = await repo.push(code(server()), files={path: "x"})
        assert (refused.status_code, refused.json()["code"]) == (422, "invalid_path"), path
    services(repo.app).settings.max_upload_bytes = 2000
    large = await repo.push(code(server()), files={"a.tf": "x" * 5000})
    assert large.status_code == 413
    folder = services(repo.app).settings.upload_dir
    assert not folder.exists() or not list(folder.iterdir())


async def test_code_is_never_repeated_in_an_error_or_the_audit_log(repo: Repo) -> None:
    await _setting(repo, accept_agent_code=True)
    secret = "hunter2-very-secret"
    wrong = await repo.push(code(server()), files={"a.tf": {"password": secret}})
    assert wrong.status_code == 422
    assert secret not in wrong.text
    await repo.commit(code(server()), files={"a.tf": secret})
    async with services(repo.app).sessionmaker() as db:
        events = list((await db.execute(select(AuditEvent.data))).scalars())
    assert secret not in json.dumps(events)
    assert {"code_files": 1}.items() <= events[-1].items()


async def test_a_key_without_the_scope_or_of_another_project_cannot_push(repo: Repo) -> None:
    reader = await agent_token(repo.app, repo.project, (AgentKeyScope.RESULTS_READ,))
    refused = await repo.push(code(server()), token=reader)
    assert (refused.status_code, refused.json()["code"]) == (403, "agent_key_scope_missing")
    async with client_for(repo.app, repo.world.admin) as http:
        made = await http.post(
            f"/api/v1/orgs/{repo.world.org.id}/projects", json={"name": "Two", "slug": "two"}
        )
        body = gzip_json(b"{}")
        async with bearer(repo.app, repo.token) as key:
            url = f"/api/v1/projects/{made.json()['id']}/scans/agent"
            assert (await key.post(url, content=body)).status_code == 404
        person = await http.post(repo.url("scans/agent"), content=body)
    assert person.status_code == 403


async def test_pushes_are_limited_per_key(repo: Repo) -> None:
    services(repo.app).settings.agent_submissions_per_hour = 1
    await repo.commit(code(server()))
    refused = await repo.push(code(server(size="t3.small")))
    assert refused.status_code == 429
    assert int(refused.headers["Retry-After"]) > 0


async def test_a_plain_stack_still_works(repo: Repo) -> None:
    document = read(repo.tmp, code(server())).model_dump_json().encode()
    async with repo.agent() as http:
        response = await http.post(repo.url("scans/agent"), content=gzip_json(document))
        extra = await http.post(
            repo.url("scans/agent"), content=gzip_json(b'{"format": 2, "surprise": 1}')
        )
        newer = await http.post(repo.url("scans/agent"), content=gzip_json(b'{"format": 3}'))
    assert response.status_code == 202, response.text
    assert response.json()["branch"] == "main"
    assert extra.status_code == 422
    assert newer.status_code == 422


async def test_a_system_of_several_deployments_is_one_scan(repo: Repo) -> None:
    stack = system(
        repo.tmp,
        {"base": code(server()), "photos": code(server("worker", "t3.small"))},
    )
    scan = await repo.commit(stack)
    assert [d["name"] for d in scan["deployments"]] == ["base", "photos"]
    assert scan["counts"]["resources"] == 2


async def test_a_push_keeps_the_environment_it_was_read_for(repo: Repo, tmp_path: Path) -> None:
    stack = read(tmp_path, code(server()))
    base = stack.deployments[0].model_copy(update={"environment": "staging"})
    scan = await repo.commit(stack.model_copy(update={"deployments": [base]}))
    shown = await repo.get(f"/api/v1/scans/{scan['id']}")
    assert shown["environment"] == shown["deployments"][0]["environment"] == "staging"


async def _upload(repo: Repo, text: str, name: str = "main.tf", **kwargs: object) -> object:
    async with client_for(repo.app, repo.world.editor) as http:
        return await http.post(
            repo.url("scans/upload"),
            files={"file": ("s.zip", zip_bytes({name: text}), "application/zip")},
            **kwargs,  # type: ignore[arg-type]
        )


async def test_an_upload_is_the_next_scan_of_a_branch(repo: Repo) -> None:
    first = await repo.commit(code(server()))
    made = await repo.send("POST", "branches", {"name": "try", "from": "main"})
    assert made.status_code == 201, made.text
    response = await _upload(
        repo,
        code(server(size="t3.small")),
        data={"branch": "try", "message": "From a zip", "parent": first["short_id"]},
    )
    assert response.status_code == 202, response.text  # type: ignore[attr-defined]
    body = response.json()  # type: ignore[attr-defined]
    assert (body["branch"], body["message"], body["short_id"]) == ("try", "From a zip", None)
    await run_jobs(repo.app)
    shown = await repo.get(f"/api/v1/scans/{body['id']}")
    assert shown["parents"] == [first["id"]]
    branches = {b["name"]: b for b in await repo.get("branches")}
    assert branches["try"]["head"]["id"] == body["id"]
    assert branches["main"]["head"]["id"] == first["id"]
    late = await _upload(
        repo, code(server()), params={"branch": "try", "parent": first["short_id"]}
    )
    assert late.json()["code"] == "not_latest"  # type: ignore[attr-defined]
    folder = services(repo.app).settings.upload_dir
    assert not list(folder.glob("*.part"))


TEMPLATE = """\
Resources:
  Api:
    Type: AWS::EC2::Instance
    Properties: {InstanceType: t3.micro, ImageId: ami-1}
"""


def _template(repo: Repo) -> ParsedStack:
    root = repo.tmp / uuid.uuid4().hex
    root.mkdir()
    (root / "template.yaml").write_text(TEMPLATE)
    return parse_stack(root, ParseOptions())


async def test_a_push_to_main_cannot_change_a_framework(repo: Repo) -> None:
    await repo.commit(code(server()))
    refused = await repo.push(_template(repo))
    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["code"] == "framework_changed"
    assert body["deployments"] == [
        {"name": "base", "before": "terraform", "after": "cloudformation"}
    ]
    assert "base was Terraform and is CloudFormation now" in body["detail"]
    assert [s["number"] for s in await repo.get("scans")] == [1]
    # On a branch it is what branches are for. A merge made on somebody's machine arrives as a
    # plain scan, and so does a step back.
    await repo.send("POST", "branches", {"name": "cfn", "from": "main"})
    await repo.commit(_template(repo), branch="cfn")
    await repo.commit(_template(repo), message="Merge cfn")
    await repo.commit(code(server()), message="Back to Terraform")


async def test_an_upload_to_main_cannot_change_a_framework(repo: Repo) -> None:
    await repo.commit(code(server()))
    sent = await _upload(repo, TEMPLATE, name="template.yaml")
    await run_jobs(repo.app)
    scan = await repo.get(f"/api/v1/scans/{sent.json()['id']}")  # type: ignore[attr-defined]
    assert scan["status"] == "failed"
    assert scan["error"].startswith("base was Terraform and is CloudFormation now.")
    assert "Start a branch" in scan["error"]


async def test_a_scan_that_cannot_be_read_never_joins_the_line(repo: Repo) -> None:
    first = await repo.commit(code(server()))
    async with client_for(repo.app, repo.world.editor) as http:
        bad = await http.post(
            repo.url("scans/upload"),
            files={"file": ("s.zip", zip_bytes({"a.txt": "nothing"}), "application/zip")},
            data={"branch": "fresh", "new_history": "true"},
        )
    assert bad.status_code == 202, bad.text
    await run_jobs(repo.app)
    assert [b["name"] for b in await repo.get("branches")] == ["main"]
    second = await repo.commit(code(server(size="t3.small")))
    assert second["parents"] == [first["id"]]


async def test_a_field_that_is_too_long_is_refused(repo: Repo) -> None:
    for name, value in (("message", "x" * 501), ("branch", "b" * 5000)):
        response = await _upload(repo, code(server()), data={name: value})
        assert response.status_code in (413, 422), name  # type: ignore[attr-defined]
    assert queued(repo.app) == []


async def test_a_deleted_scan_leaves_the_line_in_one_piece(app: FastAPI, repo: Repo) -> None:
    sizes = ("t3.micro", "t3.small", "t3.medium")
    first, second, third = [await repo.commit(code(server(size=s))) for s in sizes]
    async with client_for(app, repo.world.maintainer) as http:
        assert (await http.delete(f"/api/v1/scans/{second['id']}")).status_code == 204
    await run_jobs(app)
    shown = await repo.get(f"/api/v1/scans/{third['id']}")
    assert shown["parents"] == [first["id"]]
    row = (await repo.get("history"))["rows"][0]
    assert Decimal(row["delta_usd"]) == Decimal("21.9")
    async with client_for(app, repo.world.maintainer) as http:
        assert (await http.delete(f"/api/v1/scans/{third['id']}")).status_code == 204
    branches = await repo.get("branches")
    assert branches[0]["head"]["id"] == first["id"]


async def test_only_a_maintainer_lets_pushes_carry_code(repo: Repo) -> None:
    body = {"settings": {"accept_agent_code": True}}
    path = f"/api/v1/projects/{repo.project.id}"
    for actor in (repo.world.viewer, repo.world.editor):
        assert (await repo.send("PATCH", path, body, actor)).status_code == 403
    async with repo.agent() as http:
        assert (await http.patch(path, json=body)).status_code == 403
    assert (await repo.get(path))["settings"]["accept_agent_code"] is False
    changed = await repo.send("PATCH", path, body, repo.world.maintainer)
    assert changed.json()["settings"]["accept_agent_code"] is True


async def test_the_order_of_a_bundles_keys_does_not_matter(repo: Repo) -> None:
    stack = read(repo.tmp, code(server())).model_dump(mode="json")
    body = json.dumps({"stack": stack, "message": "Backwards", "format": 2}).encode()
    async with repo.agent() as http:
        response = await http.post(repo.url("scans/agent"), content=gzip_json(body))
    assert response.status_code == 202, response.text
    assert response.json()["message"] == "Backwards"


def test_a_bundle_shares_no_key_with_a_stack() -> None:
    assert not Bundle.model_fields.keys() & ParsedStack.model_fields.keys()
