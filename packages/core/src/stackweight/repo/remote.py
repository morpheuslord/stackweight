"""The server a project is connected to, as the history commands use it."""

from __future__ import annotations

import gzip
import json
import os
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Final, Literal, Self
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from stackweight.cli.agent_client import MAX_RETRIES, AgentClient, AgentError
from stackweight.cli.agent_config import AgentConfig, AgentConfigError
from stackweight.hiding.stack import without_secrets
from stackweight.history.figures import Figures
from stackweight.history.model import Change
from stackweight.models.parsed_stack import ParsedStack
from stackweight.repo.errors import EXIT_SERVER, BadProject, RepoError
from stackweight.repo.pricing import Side
from stackweight.repo.project import Project
from stackweight.security.model import Accepted, LiveCloud

__all__ = [
    "Offline",
    "Refused",
    "Remote",
    "RemoteBranch",
    "RemoteProject",
    "RemoteScan",
    "Who",
    "in_ci",
]

NO_PROJECT: Final = "00000000-0000-0000-0000-000000000000"
_CHANGE_TRIES: Final = 240


class Refused(RepoError):
    """The server said no, or something it did not mean to."""

    exit_code = EXIT_SERVER

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        problem: Mapping[str, object] | None = None,
        hint: str | None = None,
    ) -> None:
        """Keep what the server said."""
        super().__init__(message, hint=hint)
        self.status = status
        self.problem = dict(problem or {})

    @property
    def code(self) -> str | None:
        """The server's short word for what went wrong."""
        found = self.problem.get("code")
        return found if isinstance(found, str) else None


class Offline(Refused):
    """The server cannot be reached."""


class _Kept(BaseModel):
    """What the server says to a reading of the cloud."""

    model_config = ConfigDict(extra="ignore")

    accepted: list[Accepted] = []


class _Seen(BaseModel):
    """An answer; what a newer server adds is ignored."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class RemoteAuthor(_Seen):
    """Who made a scan."""

    name: str


class RemoteScan(_Seen):
    """A scan as the server lists it."""

    id: str
    number: int
    status: str
    short_id: str | None = None
    message: str | None = None
    display_name: str | None = None
    branch: str | None = None
    parents: list[str] = []
    tags: list[str] = []
    live: bool = False
    author: RemoteAuthor | None = None
    created_at: datetime
    total_usd: str | None = None
    holds_users: float | None = None
    web_url: str | None = None


class RemoteBranch(_Seen):
    """A branch as the server lists it."""

    id: str
    name: str
    head: RemoteScan | None = None
    from_scan_id: str | None = None
    state: str = "open"
    merged_into: str | None = None
    protected: bool = False


class RemoteOrg(_Seen):
    """An organisation."""

    name: str
    slug: str


class RemoteProject(_Seen):
    """A project the key may use."""

    id: str
    name: str
    slug: str
    org: RemoteOrg
    can_push: bool = False
    head: str | None = None


class Who(_Seen):
    """What a key acts on."""

    project_id: str | None = None
    project_name: str | None = None
    user: str | None = None
    key_name: str
    expires_at: datetime
    scopes: list[str] = []


class RemoteTag(_Seen):
    """A tag."""

    name: str
    scan_id: str


class RemoteSettings(_Seen):
    """What the project decided about its deployments."""

    roles: dict[str, Literal["live", "copy"]] = {}
    copy_of: dict[str, str] = {}
    order: list[str] = []
    owners: dict[str, str] = {}
    clusters: dict[str, str] = {}
    names: dict[str, str] = {}


class RemoteDeployment(_Seen):
    """A deployment of the newest scan."""

    name: str
    root: str
    framework: str


class RemoteDeployments(_Seen):
    """The deployments and the decisions about them; ``version`` 0 is a project without any."""

    version: int
    settings: RemoteSettings
    deployments: list[RemoteDeployment] = []


class RemoteContent(_Seen):
    """What a scan holds: enough to record it here."""

    stack: ParsedStack
    load_yaml: str | None = None


class RemoteCost(_Seen):
    """What a resource cost in one scan."""

    scan_id: str
    usd: Decimal | None = None


class RemotePreview(_Seen):
    """The figures of a system that is not saved, beside those of the branch it would go on."""

    before: Figures | None = None
    after: Figures
    change: Change | None = None


def config_of(project: Project) -> AgentConfig:
    """Return how to reach a project's server.

    Raises:
        BadProject: The project has no server, or its address is not valid.
    """
    if project.server is None:
        msg = "this project has no server"
        raise BadProject(msg, hint="Connect it with stackweight remote URL.")
    values: dict[str, object] = {
        "url": project.server,
        "project_id": project.project_id or NO_PROJECT,
        "allow_http": project.allow_http,
    }
    if project.ca_bundle is not None:
        values["ca_bundle"] = project.ca_bundle
    try:
        return AgentConfig.model_validate(values)
    except ValidationError as exc:
        why = exc.errors(include_url=False)[0]["msg"]
        msg = f"the server's address isn't valid: {why}"
        raise BadProject(msg) from None


def in_ci() -> bool:
    """Whether this runs in a CI job: nobody is waiting, and nothing here is kept."""
    return bool(os.environ.get("CI"))


class Remote(AgentClient):  # pylint: disable=too-many-public-methods  # one per endpoint
    """The history endpoints of one project.

    A server that could not be reached is not asked again by the same command, so a laptop on a
    train waits once and not for every question.
    """

    _away: str | None = None

    @classmethod
    def of(
        cls, project: Project, key: str, *, transport: httpx.BaseTransport | None = None
    ) -> Self:
        """Return the client of a project's server.

        Raises:
            BadProject: The address is not one a key may be sent to.
        """
        config = config_of(project)
        if config.ca_bundle is not None and not Path(config.ca_bundle).is_file():
            msg = f"there is no file {config.ca_bundle} (ca_bundle of the project)"
            raise BadProject(msg)
        try:
            return cls(config, key, transport=transport, retries=MAX_RETRIES if in_ci() else 1)
        except AgentConfigError as exc:
            raise BadProject(str(exc)) from None

    # -- asking --------------------------------------------------------------------------------

    def _send(
        self,
        method: str,
        path: str,
        *,
        body: object = None,
        packed: bytes | None = None,
        params: Mapping[str, str] | None = None,
        extra: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        if params:
            path = f"{path}?{httpx.QueryParams(params)}"
        if self._away is not None:
            raise Offline(self._away)
        content, kind = packed, "application/gzip"
        if body is not None:
            content, kind = json.dumps(body).encode("utf-8"), "application/json"
        try:
            return self._request(
                method,
                path,
                content=content,
                headers={
                    **({"Content-Type": kind} if content is not None else {}),
                    **(extra or {}),
                },
                hints=_HINTS,
            )
        except AgentError as exc:
            if exc.status is None:
                self._away = str(exc)
                raise Offline(self._away) from None
            hint = _HELP.get(exc.status)
            raise Refused(str(exc), status=exc.status, problem=exc.problem, hint=hint) from None

    def _read[M: BaseModel](self, model: type[M], response: httpx.Response) -> M:
        try:
            return model.model_validate_json(response.content)
        except ValidationError:
            raise _not_understood(response) from None

    def _list[M: BaseModel](self, model: type[M], response: httpx.Response) -> list[M]:
        try:
            body = json.loads(response.content)
            if isinstance(body, list):
                return [model.model_validate(row) for row in body]
        except ValueError:  # pydantic's errors are ValueErrors too
            pass
        raise _not_understood(response)

    def _in_project(self, path: str) -> str:
        return f"/api/v1/projects/{self.config.project_id}/{path}"

    # -- who and what --------------------------------------------------------------------------

    def who(self) -> Who:
        """Return what the key acts on."""
        return self._read(Who, self._send("GET", "/api/v1/agent/whoami"))

    def projects(self) -> list[RemoteProject]:
        """Return the projects the key may use."""
        return self._list(RemoteProject, self._send("GET", "/api/v1/agent/projects"))

    def new_project(self, name: str, slug: str) -> RemoteProject:
        """Create a project; only a personal key may."""
        body = {"name": name, "slug": slug}
        return self._read(RemoteProject, self._send("POST", "/api/v1/agent/projects", body=body))

    def deployments(self) -> RemoteDeployments:
        """Return the deployments and what was decided about them."""
        return self._read(RemoteDeployments, self._send("GET", self._in_project("deployments")))

    def set_deployments(self, settings: RemoteSettings, version: int) -> RemoteDeployments:
        """Change what was decided about the deployments, if nobody else did since ``version``."""
        response = self._send(
            "PUT",
            self._in_project("deployments"),
            body=settings.model_dump(mode="json"),
            extra={"If-Match": f'"{version}"'},
        )
        return self._read(RemoteDeployments, response)

    # -- the history ---------------------------------------------------------------------------

    def branches(self) -> list[RemoteBranch]:
        """Return the branches with their newest scans."""
        return self._list(RemoteBranch, self._send("GET", self._in_project("branches")))

    def tags(self) -> list[RemoteTag]:
        """Return the tags."""
        return self._list(RemoteTag, self._send("GET", self._in_project("tags")))

    def scans(self) -> list[RemoteScan]:
        """Return every scan, the newest first."""
        return self._list(RemoteScan, self._send("GET", self._in_project("scans")))

    def scan(self, scan_id: str) -> RemoteScan:
        """Return one scan."""
        return self._read(RemoteScan, self._send("GET", f"/api/v1/scans/{quote(scan_id)}"))

    def content(self, scan_id: str) -> RemoteContent:
        """Return what a scan holds."""
        path = f"/api/v1/scans/{quote(scan_id)}/content"
        found = self._read(RemoteContent, self._send("GET", path))
        # A scan from before secrets were hidden may still hold some.
        return found.model_copy(update={"stack": without_secrets(found.stack)})

    def push(self, side: Side, **fields: object) -> RemoteScan:
        """Send a whole system as one scan."""
        path = self._in_project("scans/agent")
        return self._read(RemoteScan, self._send("POST", path, packed=_packed(side, fields)))

    def preview(
        self, side: Side, branch: str, after: str | None, *, change: bool = False
    ) -> RemotePreview:
        """Return what a system would cost and hold as the scan after ``after``, unsaved.

        With ``change`` also why the price and the load differ from that scan's.
        """
        fields: dict[str, object] = {"branch": branch, "parent": after}
        response = self._send(
            "POST",
            self._in_project("scans/preview"),
            packed=_packed(side, fields),
            params={"change": "true"} if change else None,
        )
        return self._read(RemotePreview, response)

    def set_live_cloud(self, live: LiveCloud, environment: str | None = None) -> list[Accepted]:
        """Send the running cloud for the security map, in place of the one sent before.

        Each environment has one of its own; without a name it is the one for all the others.
        Returns the problems that people leave as they are in the project.
        """
        response = self._send(
            "PUT",
            self._in_project("live-cloud"),
            packed=live.packed(),
            params={"environment": environment} if environment else None,
        )
        return self._read(_Kept, response).accepted

    def new_branch(self, name: str, start: str) -> RemoteBranch:
        """Start a branch from a scan."""
        body = {"name": name, "from": start}
        return self._read(RemoteBranch, self._send("POST", self._in_project("branches"), body=body))

    def rename_branch(self, branch_id: str, name: str) -> RemoteBranch:
        """Give a branch another name."""
        path = f"/api/v1/branches/{quote(branch_id)}"
        return self._read(RemoteBranch, self._send("PATCH", path, body={"name": name}))

    def delete_branch(self, branch_id: str, *, force: bool) -> None:
        """Delete a branch's name; its scans are kept."""
        path = f"/api/v1/branches/{quote(branch_id)}"
        self._send("DELETE", path, params={"force": "true"} if force else None)

    def merge(self, source: str, into: str, message: str, choices: Mapping[str, str]) -> RemoteScan:
        """Merge one branch into another."""
        body = {"from": source, "into": into, "message": message, "choices": dict(choices)}
        response = self._send("POST", self._in_project("merges"), body=body)
        try:
            return RemoteScan.model_validate(json.loads(response.content)["scan"])
        except (ValueError, KeyError, TypeError):
            raise _not_understood(response) from None

    def restore(self, scan_id: str, branch: str, message: str) -> RemoteScan:
        """Make a new scan with the content of an earlier one."""
        body = {"scan": scan_id, "branch": branch, "message": message}
        return self._read(RemoteScan, self._send("POST", self._in_project("restores"), body=body))

    def tag(self, name: str, scan_id: str) -> None:
        """Name a scan, or move the name to it."""
        self._send("PUT", self._in_project(f"tags/{quote(name, safe='')}"), body={"scan": scan_id})

    def untag(self, name: str) -> None:
        """Remove a tag."""
        self._send("DELETE", self._in_project(f"tags/{quote(name, safe='')}"))

    # -- comparisons ---------------------------------------------------------------------------

    def change(self, before: str, after: str) -> Change:
        """Return what differs between two scans, waiting until the server has worked it out."""
        params = {"from": before, "to": after}
        for _ in range(_CHANGE_TRIES):
            response = self._send("GET", self._in_project("changes"), params=params)
            if response.status_code != 202:
                return self._read(Change, response)
            self._sleep(0.5)
        msg = "the server is still working out what changed"
        raise Refused(msg, hint="Ask again in a minute.")

    def resource_history(self, address: str, branch: str) -> list[RemoteCost]:
        """Return what a resource cost in each scan of a branch."""
        params = {"address": address, "branch": branch}
        path = self._in_project("resources/history")
        return self._list(RemoteCost, self._send("GET", path, params=params))


def _packed(side: Side, fields: Mapping[str, object]) -> bytes:
    """Return a push as the server takes it: one JSON object, compressed.

    Secrets are hidden when code is read. They are here once more, so that nothing that was
    recorded or kept in another way can take one along.
    """
    body = {
        "format": 2,
        **{k: v for k, v in fields.items() if v is not None},
        "load_yaml": side.load_yaml,
        "stack": without_secrets(side.stack).model_dump(mode="json", by_alias=True),
    }
    raw = json.dumps(body, separators=(",", ":"), ensure_ascii=False)
    return gzip.compress(raw.encode("utf-8", "surrogatepass"), compresslevel=6, mtime=0)


def _not_understood(response: httpx.Response) -> Refused:
    msg = f"the server's answer was not understood (HTTP {response.status_code})"
    hint = "It may be an older Stackweight than this one. Update the server."
    return Refused(msg, status=response.status_code, hint=hint)


_HINTS: Final[Mapping[int, str]] = {
    401: "the server doesn't accept this key any more; it may have expired or been disconnected",
    403: "you may not do this in this project",
    404: "the server doesn't have this, or this key may not see it",
    409: "the server refused",
    422: "the server refused",
}
_HELP: Final[Mapping[int, str]] = {401: "Sign in again with stackweight login."}
