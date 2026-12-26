"""Uploads read for one environment: the choice is kept, listed and carried to an edit."""

import json
import uuid

from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.history import run_jobs
from server_support.scans import zip_bytes
from server_support.world import ProjectWorld, build_project_world

from stackweight_server.db.models import Project

CODE = """
provider "aws" { region = "us-east-1" }
variable "size" { default = 1 }
variable "db_password" { default = "" }
resource "aws_autoscaling_group" "web" {
  min_size = 1
  max_size = var.size
}
resource "aws_db_instance" "main" { password = var.db_password }
"""
SECRET = "Fixture" + "Word7x9Q"
FILES = {
    "main.tf": CODE,
    "prod.tfvars": f'size = 20\ndb_password = "{SECRET}"\n',
    "staging.tfvars": "size = 3\n",
}
ZIP = {"Content-Type": "application/zip"}


async def _keep_uploads(app: FastAPI, world: ProjectWorld) -> None:
    async with services(app).sessionmaker() as db:
        project = await db.get(Project, world.project.id)  # type: ignore[union-attr]
        assert project is not None
        project.settings = {**(project.settings or {}), "retain_uploads": True}
        await db.commit()


async def test_the_environments_of_an_archive_are_listed_before_a_scan(app: FastAPI) -> None:
    world = await build_project_world(app)
    url = f"/api/v1/projects/{world.project.id}/scans/environments"  # type: ignore[union-attr]
    async with client_for(app, world.editor) as http:
        found = await http.post(url, content=zip_bytes(FILES), headers=ZIP)
        bad = await http.post(url, content=b"PK\x03\x04broken", headers=ZIP)
    assert found.status_code == 200, found.text
    assert found.json() == [
        {"name": "prod", "files": ["prod.tfvars"]},
        {"name": "staging", "files": ["staging.tfvars"]},
    ]
    assert bad.status_code == 422
    async with client_for(app, world.viewer) as http:
        assert (await http.post(url, content=zip_bytes(FILES), headers=ZIP)).status_code == 403
    directory = services(app).settings.upload_dir
    assert not directory.exists() or list(directory.iterdir()) == []


async def test_an_upload_is_read_for_the_environment_it_names(app: FastAPI) -> None:
    world = await build_project_world(app)
    await _keep_uploads(app, world)
    base = f"/api/v1/projects/{world.project.id}"  # type: ignore[union-attr]
    async with client_for(app, world.editor) as http:
        plain = await http.post(f"{base}/scans/upload", content=zip_bytes(FILES), headers=ZIP)
        picked = await http.post(
            f"{base}/scans/upload",
            files={"file": ("s.zip", zip_bytes(FILES), "application/zip")},
            data={"environment": "prod"},
        )
        assert plain.status_code == picked.status_code == 202, picked.text
        await run_jobs(app)
        first, second = plain.json()["id"], picked.json()["id"]
        before = (await http.get(f"/api/v1/scans/{first}/environments")).json()
        assert before["environment"] is None
        assert [(e["name"], e["status"]) for e in before["environments"]] == [
            ("prod", "unused"),
            ("staging", "unused"),
        ]
        change = before["environments"][0]["sets"][0]
        assert (change["attribute"], change["value"], change["now"]) == ("max_size", "20", "1")
        shown = (await http.get(f"/api/v1/scans/{second}")).json()
        assert shown["environment"] == "prod"
        assert shown["deployments"][0]["environment"] == "prod"
        # The same files again, for another environment.
        again = await http.post(
            f"/api/v1/scans/{second}/revisions", json={"environment": "staging"}
        )
        assert again.status_code == 202, again.text
        assert again.json()["environment"] == "staging"
        assert again.json()["message"] == "Scan #2 read for staging"
        same = await http.post(f"/api/v1/scans/{second}/revisions", json={"environment": "prod"})
        assert same.json()["code"] == "no_changes"
        edited = await http.post(
            f"/api/v1/scans/{second}/revisions",
            json={"changes": [{"path": "prod.tfvars", "content": "size = 30\n"}]},
        )
        assert edited.json()["environment"] == "prod"
        await run_jobs(app)
        texts = [
            json.dumps((await http.get(f"/api/v1/scans/{i}{path}")).json())
            for i in (first, second)
            for path in ("", "/environments", "/graph", "/unknowns")
        ]
    assert not any(SECRET in t for t in texts)


async def test_an_environment_that_is_not_there_fails_the_scan(app: FastAPI) -> None:
    world = await build_project_world(app)
    base = f"/api/v1/projects/{world.project.id}"  # type: ignore[union-attr]
    async with client_for(app, world.editor) as http:
        sent = await http.post(
            f"{base}/scans/upload?environment=qa", content=zip_bytes(FILES), headers=ZIP
        )
        await run_jobs(app)
        scan = (await http.get(f"/api/v1/scans/{uuid.UUID(sent.json()['id'])}")).json()
        long = await http.post(
            f"{base}/scans/upload",
            files={"file": ("s.zip", zip_bytes(FILES), "application/zip")},
            data={"environment": "x" * 101},
        )
    assert scan["status"] == "failed"
    assert scan["error"] == "There is no environment called qa (there are: prod, staging)."
    assert long.status_code == 422
