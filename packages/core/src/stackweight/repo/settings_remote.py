"""What a project decided about itself on its server, and changing that from here."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

from stackweight.repo.errors import RepoError
from stackweight.repo.project import Repository
from stackweight.repo.reading import settings_for
from stackweight.repo.remote import Refused, Remote, RemoteAuthor, RemoteDeployments

__all__ = ["LoadVersion", "SettingsRemote", "send_settings"]

_TRIES: Final = 2


class _Seen(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class ScanName(_Seen):
    """A scan, by its number."""

    number: int


class LoadVersion(_Seen):
    """A version of the load definition."""

    set_id: str
    version: int
    message: str | None = None
    author: RemoteAuthor | None = None
    at: datetime
    branch: str | None = None
    in_use: bool = False
    used_by: list[ScanName] = []
    delta_usd: str | None = None
    holds_after: float | None = None


class _Yaml(_Seen):
    source_yaml: str


_VERSIONS: Final = TypeAdapter(list[LoadVersion])


class SettingsRemote(Remote):
    """The server, for the project's own settings and its load versions."""

    def rename_project(self, name: str) -> None:
        """Give the project another name."""
        path = f"/api/v1/projects/{self.config.project_id}"
        self._send("PATCH", path, body={"name": name})

    def save_deployments(self, settings: dict[str, Any], version: int) -> RemoteDeployments:
        """Replace what is decided about the deployments, if it is still at ``version``."""
        response = self._send(
            "PUT",
            self._in_project("deployments"),
            body=settings,
            extra={"If-Match": f'"{version}"'},
        )
        return self._read(RemoteDeployments, response)

    def load_versions(self) -> list[LoadVersion]:
        """Return the versions of the load definition, the newest first."""
        response = self._send("GET", self._in_project("load/versions"))
        try:
            return _VERSIONS.validate_json(response.content)
        except ValidationError:
            msg = "the server's answer was not understood"
            raise Refused(msg, status=response.status_code) from None

    def load_text(self, version: LoadVersion) -> str:
        """Return the YAML of one version."""
        path = f"/api/v1/definition-sets/{version.set_id}/versions/{version.version}"
        return self._read(_Yaml, self._send("GET", path)).source_yaml


def _new_names(found: RemoteDeployments, here: Mapping[str, str]) -> dict[str, str]:
    """Return the names given here to deployments the server knows under another one."""
    out = {}
    for d in found.deployments:
        name = here.get(f"{d.framework}:{d.root}")
        if name is not None and name != d.name:
            out[f"{d.framework}:{d.root}"] = name
    return out


def send_settings(repo: Repository, remote: SettingsRemote) -> bool:
    """Tell the server what is decided here about the deployments.

    Returns whether anything was different there. What the server knows and this folder does not,
    such as the owner of something declared elsewhere, is kept.

    Raises:
        Refused: The server does not let this key change it.
        RepoError: Somebody else changes it at the same time, again and again.
    """
    here = settings_for(repo.project(), repo.owners())
    for _ in range(_TRIES):
        found = remote.deployments()
        there = found.settings.model_dump()
        wanted = there | {
            "roles": there["roles"] | here.roles,
            "copy_of": {
                name: of
                for name, of in (there["copy_of"] | here.copy_of).items()
                if (there["roles"] | here.roles).get(name) == "copy"
            },
            "order": here.order or there["order"],
            "owners": there["owners"] | here.owners,
            "clusters": there["clusters"] | here.clusters,
            "names": there["names"] | _new_names(found, here.names),
        }
        if wanted == there:
            return False
        try:
            remote.save_deployments(wanted, found.version)
        except Refused as exc:
            if exc.code != "version_conflict":
                raise
            continue
        return True
    msg = "somebody else is changing the project's settings; try again"
    raise RepoError(msg)
