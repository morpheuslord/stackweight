"""Environments that a wrapper keeps in files of its own: Terragrunt and helmfile.

Both work out values when they run, so their files are named and not read.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Final

from stackweight.environments.found import Found, folders_of, named_files
from stackweight.environments.names import folder_environment
from stackweight.ingest.tree import Tree

__all__ = ["wrapper_environments"]

_HELMFILE: Final = re.compile(r"helmfile(?:\.d/.+)?\.ya?ml(?:\.gotmpl)?$|helmfile\.d/")
_SECTION: Final = re.compile(r"^environments:[ \t]*(?:#.*)?$", re.MULTILINE)
_KEY: Final = re.compile(r"^(?P<pad>[ \t]+)(?P<name>[\w-]+):", re.MULTILINE)
_INPUTS: Final = re.compile(r"^\s*(?:inputs|\"inputs\")\s*[=:]", re.MULTILINE)
_TERRAGRUNT: Final = (
    "Terragrunt works out its inputs when it runs. Write them to a .tfvars file, or give them "
    "with --var"
)
_HELMFILE_WHY: Final = (
    "helmfile works out its values when it runs. Give the chart's values file with --values"
)


def _helmfile(text: str) -> Iterator[str]:
    start = _SECTION.search(text)
    if start is None:
        return
    pad: str | None = None
    for line in text[start.end() :].splitlines():
        if not line.strip() or line.lstrip().startswith(("#", "{{")):
            continue
        match = _KEY.match(line)
        if not line[0].isspace():
            return
        if match is not None and (pad is None or match["pad"] == pad):
            pad = match["pad"]
            yield match["name"]


def wrapper_environments(tree: Tree) -> list[Found]:
    """Return what Terragrunt and helmfile name."""
    out: list[Found] = []
    for file in named_files(tree, "terragrunt.hcl", "terragrunt.hcl.json"):
        if ".terragrunt-cache" in file or not _INPUTS.search(tree.text(Path(file)) or ""):
            continue
        found = folder_environment(folders_of(file))
        if found is not None:
            out.append(Found(found[1], None, (file,), "unread", why=_TERRAGRUNT))
    for file in named_files(tree, ".yaml", ".yml", ".gotmpl"):
        if _HELMFILE.search(PurePosixPath(file).as_posix()):
            names = _helmfile(tree.text(Path(file)) or "")
            out += [
                Found(n, None, (file,), "unread", why=_HELMFILE_WHY)
                for n in names
                if n != "default"
            ]
    return out
