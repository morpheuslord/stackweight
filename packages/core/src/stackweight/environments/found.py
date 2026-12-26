"""What was found about one environment of one root, as data."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Literal

from stackweight.environments.names import canonical
from stackweight.ingest.tree import Tree
from stackweight.models.parsed_stack import Framework

__all__ = [
    "Found",
    "Picked",
    "Place",
    "Way",
    "beside",
    "folders_of",
    "named_files",
    "nearest",
    "unique",
    "with_shared",
]

type Way = Literal[
    "files", "folder", "workspace", "setting", "section", "stage", "inventory", "group", "unread"
]
"""How an environment is told apart: ``files`` with values, a root in a ``folder`` of its own, the
Terraform ``workspace``, the value of one ``setting`` (a variable or parameter), a ``section`` of
``samconfig.toml``, a CDK ``stage``, an Ansible ``inventory`` or a host ``group``, or something that
is named and can't be read."""


@dataclass(frozen=True, slots=True)
class Place:
    """One root of one framework, by its path from the top of the stack."""

    framework: Framework
    root: str

    @property
    def key(self) -> str:
        """The name of the root among those of every framework."""
        return f"{self.framework}:{self.root}"


@dataclass(frozen=True, slots=True)
class Found:
    """One environment of one root.

    Attributes:
        name: The name as it is written there.
        place: The root it is of; ``None`` for what no root reads.
        files: The files behind it, from the top of the stack, later ones winning.
        way: How it is told apart from the others.
        setting: The variable or parameter that takes its name.
        why: Why it can't be read, when it can't.
        current: Whether the code itself picks it when nobody does.
    """

    name: str
    place: Place | None
    files: tuple[str, ...]
    way: Way = "files"
    setting: str = ""
    why: str = ""
    current: bool = False


@dataclass(frozen=True, slots=True)
class Picked:
    """What one root is read with for the environment picked for it.

    Attributes:
        name: The environment, as it is written there.
        files: Value files, absolute, later ones winning.
        settings: Variables or parameters that take its name.
        workspace: The Terraform workspace, when the code asks for it.
        section: The section of ``samconfig.toml``.
        stage: The CDK stage.
        inventory: The Ansible inventory, absolute.
        group: The group of hosts.
    """

    name: str
    files: tuple[Path, ...] = ()
    settings: Mapping[str, str] = field(default_factory=dict)
    workspace: str | None = None
    section: str | None = None
    stage: str | None = None
    inventory: Path | None = None
    group: str | None = None


def folders_of(path: str) -> tuple[str, ...]:
    """Return the folders of a path, the outermost first."""
    parts = PurePosixPath(path).parts
    return parts[:-1] if parts else ()


def nearest(path: str, homes: Iterable[str]) -> str | None:
    """Return the innermost of ``homes`` that a file is in, or ``None``."""
    known = set(homes)
    for parent in PurePosixPath(path).parents:
        if parent.as_posix() in known:
            return parent.as_posix()
    return None


def beside(path: str, roots: Sequence[str]) -> list[str]:
    """Return the roots a file outside all of them is for: those under the nearest folder above.

    A folder or file named after some of them (``env/prod/network.tfvars``) is for those alone.
    """
    if not roots:
        return []
    under: list[str] = []
    for parent in PurePosixPath(path).parents:
        under = [r for r in roots if PurePosixPath(r).is_relative_to(parent)]
        if parent.as_posix() == ".":
            under = list(roots)
        if under:
            break
    said = {part.lower() for part in PurePosixPath(path).with_suffix("").parts}
    said |= {word for part in said for word in part.split(".")}
    named = [r for r in under if PurePosixPath(r).stem.lower() in said]
    return named or under


def unique(found: Iterable[Found]) -> list[Found]:
    """Return one entry for each environment, root and way, with the files of all of them."""
    out: dict[tuple[str, Place | None, Way, str], Found] = {}
    for item in found:
        key = (canonical(item.name), item.place, item.way, item.setting)
        first = out.get(key)
        if first is None:
            out[key] = item
        else:
            files = tuple(dict.fromkeys([*first.files, *item.files]))
            out[key] = replace(
                first,
                files=files,
                why=first.why or item.why,
                current=first.current or item.current,
            )
    return list(out.values())


def named_files(tree: Tree, *suffixes: str) -> list[str]:
    """Return every file whose name ends so, sorted by path, claimed or not."""
    return sorted(f.as_posix() for f in tree.every() if f.name.lower().endswith(suffixes))


def with_shared(found: Iterable[Found], shared: Mapping[Place, Sequence[str]]) -> list[Found]:
    """Put the files every environment uses in front of each one's own.

    Where a root has only such files (``common.tfvars`` alone), each is one by itself, so that it is
    still named.
    """
    listed = list(found)
    out = []
    for item in listed:
        first = shared.get(item.place, ()) if item.place is not None else ()
        out.append(replace(item, files=(*first, *item.files)))
    has = {item.place for item in listed}
    for place, files in shared.items():
        if place not in has:
            out += [Found(PurePosixPath(f).name.partition(".")[0], place, (f,)) for f in files]
    return out
