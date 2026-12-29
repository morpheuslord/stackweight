"""The ``.stackweight`` folder: finding it, and the settings kept in it.

==============  ==============================================================
``project``     The server, the project and its deployments (TOML).
``load``        What the users do: the load definition (YAML).
``overlaps``    Which deployment owns a thing two of them declare (TOML).
``history/``    The scans, the branches and what isn't pushed yet.
==============  ==============================================================

The first three belong in version control beside the code, so a teammate or a CI job reads the
system the same way. ``history/`` is each machine's own; a ``.gitignore`` inside the folder says
so. No password and no key is ever written here.
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Final, Literal, cast

from stackweight.models.parsed_stack import with_slashes
from stackweight.repo.errors import BadProject, NoRepository
from stackweight.repo.files import read_bytes, write_atomic
from stackweight.repo.store import MAIN, Refs, Store

__all__ = ["FOLDER", "DeploymentEntry", "Project", "Repository", "slug"]

FOLDER: Final = ".stackweight"
_HEAD: Final = (
    "# What Stackweight knows about this system. The commands write it; you can edit it too.\n"
    "# No password or key belongs here: stackweight login keeps yours in the system's keyring.\n"
)
_SECRET: Final = re.compile(r"(^|_)(key|token|password|secret)s?$|swk_[A-Za-z0-9]+_[A-Za-z0-9]+")

type Role = Literal["live", "copy"]


@dataclass(slots=True)
class DeploymentEntry:
    """What a person said about one deployment.

    Attributes:
        name: Its name.
        root: The folder or file it is in, relative to the project, with ``/``. It may lead out
            of the project (``../k8s/feed``).
        framework: What it was written in when it was last recorded.
        role: ``live`` or ``copy``; ``None`` while nobody has said, which counts as live.
        copy_of: The deployment a copy stands for.
        cluster: The cluster a Kubernetes deployment runs on: an address in the system, or
            ``eks``, ``aks``, ``gke`` or ``self_managed``.
        runs_on: What its pods run on when the code has no cluster, as ``--cluster`` takes it:
            ``service=gke,region=europe-west1,node_type=e2-standard-4``.
        environment: The environment its code is read for, when it is not the project's.
    """

    name: str
    root: str
    framework: str | None = None
    role: Role | None = None
    copy_of: str | None = None
    cluster: str | None = None
    runs_on: str | None = None
    environment: str | None = None


@dataclass(slots=True)
class Project:
    """The ``project`` file.

    Attributes:
        name: What the project is called.
        server: Address of the Stackweight server; ``None`` works on this machine alone.
        project_id: The project's id there.
        slug: Its short name there.
        ca_bundle: Certificate authorities to trust for the server.
        allow_http: Allow ``http://`` for a server on this machine.
        load: Where the load definition is, when it is not ``.stackweight/load``.
        prices: Price snapshot files to work out costs with here.
        var_files: Files with values, as ``--var-file`` takes them.
        workspace: The Terraform workspace.
        environment: The environment every deployment is read for, such as ``prod``.
        ignore: Folders that are not a part of the system, such as ``examples``; ``*`` works.
        paths: Only these folders are read, when any are given.
        elsewhere: Deployments whose code is in another repository. A push from here leaves them
            as the last scan has them.
        author: Who versions recorded without a server are by.
        deployments: In order; the first is the base.
    """

    name: str = "system"
    server: str | None = None
    project_id: str | None = None
    slug: str | None = None
    ca_bundle: str | None = None
    allow_http: bool = False
    load: str | None = None
    prices: list[str] = field(default_factory=list)
    var_files: list[str] = field(default_factory=list)
    workspace: str | None = None
    environment: str | None = None
    ignore: list[str] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)
    elsewhere: list[str] = field(default_factory=list)
    author: str | None = None
    deployments: list[DeploymentEntry] = field(default_factory=list)

    def entry(self, name: str) -> DeploymentEntry | None:
        """Return what is known about the deployment with this name."""
        return next((d for d in self.deployments if d.name == name), None)


def slug(text: str) -> str:
    """Return a short name made of lowercase letters, digits and hyphens."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "system"


def _toml(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "[" + ", ".join(_toml(v) for v in value) + "]"
    # JSON's escapes are valid in a TOML string; DEL has to be escaped as well.
    return json.dumps(str(value), ensure_ascii=False).replace("\x7f", "\\u007f")


def _read_toml(path: Path) -> dict[str, Any]:
    raw = read_bytes(path)
    if raw is None:
        return {}
    try:
        return tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        msg = f"{path} is not valid: {exc}"
        raise BadProject(msg) from None


def _checked[T](kind: type[T], data: Mapping[str, Any], path: Path) -> dict[str, Any]:
    """Return the known settings of a table after checking each one's type."""
    out: dict[str, Any] = {}
    known = {f.name: f for f in fields(cast("Any", kind)) if f.name != "deployments"}
    for key, value in data.items():
        if key in ("deployment", "deployments"):
            continue
        if _SECRET.search(key) or (isinstance(value, str) and _SECRET.search(value)):
            msg = f"{path} has a key or a password in it ({key})"
            raise BadProject(msg, hint="Take it out and use stackweight login instead.")
        if key not in known:
            continue  # a newer release's; it is lost only when the file is written again
        listed = str(known[key].type).startswith("list")
        fits = (
            isinstance(value, list) and all(isinstance(v, str) for v in value)
            if listed
            else isinstance(value, bool)
            if key == "allow_http"
            else isinstance(value, str)
        )
        if not fits:
            msg = f"{path}: {key} has the wrong kind of value"
            raise BadProject(msg)
        out[key] = value
    return out


def _entry(data: object, path: Path) -> DeploymentEntry:
    if not isinstance(data, dict):
        msg = f"{path}: every [[deployment]] needs a name and a root"
        raise BadProject(msg)
    given = _checked(DeploymentEntry, data, path)
    if not given.get("name") or not given.get("root"):
        msg = f"{path}: every [[deployment]] needs a name and a root"
        raise BadProject(msg)
    if given.get("role", "live") not in ("live", "copy"):
        msg = f"{path}: the role of {given['name']} is live or copy"
        raise BadProject(msg)
    given["root"] = with_slashes(given["root"])
    return DeploymentEntry(**given)


class Repository:
    """One project's ``.stackweight`` folder and the code beside it."""

    def __init__(self, root: Path) -> None:
        """Open the project in ``root``; :meth:`find` and :meth:`create` check it first."""
        self.root = root
        self.folder = root / FOLDER
        self.store = Store(self.folder / "history")

    # -- finding and making --------------------------------------------------------------------

    @classmethod
    def look(cls, start: Path) -> Repository | None:
        """Return the project ``start`` is in, or ``None``."""
        here = start.resolve()
        for folder in (here, *here.parents):
            if (folder / FOLDER / "project").is_file():
                return cls(folder)
        return None

    @classmethod
    def find(cls, start: Path) -> Repository:
        """Return the project ``start`` is in, looking in the folders above it as git does.

        Raises:
            NoRepository: There is none.
        """
        found = cls.look(start)
        if found is None:
            msg = f"there is no Stackweight project in {start.resolve()} or above it"
            raise NoRepository(msg, hint="Start one here with stackweight init.")
        return found

    @classmethod
    def create(cls, root: Path, project: Project) -> Repository:
        """Start a project in ``root``; one that is there keeps its history."""
        repo = cls(root.resolve())
        write_atomic(repo.folder / ".gitignore", b"# This machine's own scans.\nhistory/\n")
        repo.save_project(project)
        if not repo.store.exists():
            repo.store.save(Refs())
        return repo

    # -- settings ------------------------------------------------------------------------------

    @property
    def project_path(self) -> Path:
        """The ``project`` file."""
        return self.folder / "project"

    @property
    def overlaps_path(self) -> Path:
        """The ``overlaps`` file."""
        return self.folder / "overlaps"

    def project(self) -> Project:
        """Return what the ``project`` file says.

        Raises:
            BadProject: It is not valid, or a key or password is in it.
        """
        path = self.project_path
        data = _read_toml(path)
        found = Project(**_checked(Project, data, path))
        listed = data.get("deployment", [])
        if not isinstance(listed, list):
            msg = f"{path}: write deployments as [[deployment]]"
            raise BadProject(msg)
        found.deployments = [_entry(d, path) for d in listed]
        return found

    def save_project(self, project: Project) -> None:
        """Write the ``project`` file."""
        lines = [_HEAD]
        for f in fields(project):
            value = getattr(project, f.name)
            if f.name != "deployments" and value not in (None, [], False):
                lines.append(f"{f.name} = {_toml(value)}\n")
        for entry in project.deployments:
            lines.append("\n[[deployment]]\n")
            for f in fields(entry):
                value = getattr(entry, f.name)
                if value is not None:
                    lines.append(f"{f.name} = {_toml(value)}\n")
        write_atomic(self.project_path, "".join(lines).encode("utf-8"))

    def owners(self) -> dict[str, str]:
        """Return which deployment owns each thing two of them declare, by address."""
        data = _read_toml(self.overlaps_path)
        if not all(isinstance(v, str) for v in data.values()):
            msg = f'{self.overlaps_path}: write each line as "address" = "deployment"'
            raise BadProject(msg)
        return {str(k): str(v) for k, v in data.items()}

    def save_owners(self, owners: Mapping[str, str]) -> None:
        """Write the ``overlaps`` file."""
        head = '# Which deployment counts a thing that two of them declare. "both" is two things.\n'
        lines = [f"{_toml(a)} = {_toml(o)}\n" for a, o in sorted(owners.items())]
        write_atomic(self.overlaps_path, (head + "".join(lines)).encode("utf-8"))

    # -- the load definition -------------------------------------------------------------------

    def load_path(self, project: Project | None = None) -> Path:
        """Return where the load definition is, whether or not it is there yet."""
        given = (project or self.project()).load
        return self.root / given if given else self.folder / "load"

    def load_yaml(self, project: Project | None = None) -> str | None:
        """Return the load definition's text, or ``None`` when there is none.

        Raises:
            BadProject: It is not text.
        """
        path = self.load_path(project)
        raw = read_bytes(path)
        if raw is None:
            return None
        try:
            return raw.decode("utf-8-sig").replace("\r\n", "\n")
        except UnicodeDecodeError:
            msg = f"{path} is not UTF-8 text"
            raise BadProject(msg) from None

    def save_load(self, text: str, project: Project | None = None) -> Path:
        """Write the load definition and return where it is."""
        path = self.load_path(project)
        write_atomic(path, text.encode("utf-8"))
        return path

    # -- paths ---------------------------------------------------------------------------------

    def shown(self, path: Path) -> str:
        """Return a path as it is kept in the ``project`` file: relative, with ``/``.

        A folder on another drive has no relative path; it is kept as it is.
        """
        try:
            text = os.path.relpath(path.resolve(), self.root)
        except ValueError:  # pragma: no cover - only between drives of Windows
            return path.resolve().as_posix()
        return Path(text).as_posix()

    def is_inside(self, root: str) -> bool:
        """Whether a deployment's root is in the project's folder."""
        return not (root == ".." or root.startswith("../") or Path(root).is_absolute())

    def branch(self) -> str:
        """Return the branch the folder is on."""
        return self.store.refs().head if self.store.exists() else MAIN
