"""Environments of Terraform roots: variable files, workspaces and a variable that names one."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Final

from stackweight.environments.found import (
    Found,
    Place,
    beside,
    folders_of,
    named_files,
    nearest,
    with_shared,
)
from stackweight.environments.names import (
    ENVIRONMENT_FOLDERS,
    SHARED,
    folder_environment,
    is_known,
    left_of,
)
from stackweight.ingest.tree import Tree

__all__ = ["SETTING_NAMES", "in_blocks", "terraform_environments"]

_VALUES: Final = (".tfvars", ".tfvars.json")
_CODE: Final = (".tf", ".tf.json")
_NOISE: Final = frozenset(
    {"terraform", "tfvars", "tf", "vars", "var", "variables", "values", "env", "main", "inputs"}
    | {"parameters", "params", "config", "settings"}
)
_VALUE_FOLDERS: Final = ENVIRONMENT_FOLDERS | {"tfvars", "vars", "variables", "config", "configs"}
SETTING_NAMES: Final = frozenset(
    {"env", "environment", "stage", "env_name", "environment_name", "deployment_environment"}
    | {"deploy_env", "envname", "environmentname", "envtype", "env_type", "environmenttype"}
    | {"environment_type", "stagename", "stage_name", "deploymentenvironment", "deployenv"}
)
"""Names of variables and parameters that hold the name of an environment."""
_WORKSPACE: Final = "terraform.workspace"
_SETTING: Final = r"var\.(?:" + "|".join(sorted(SETTING_NAMES)) + ")"
_WHO: Final = rf"(?P<who>terraform\.workspace|{_SETTING})\b"
_EQUAL: Final = re.compile(rf"\b{_WHO}\s*[!=]=\s*\"(?P<name>[\w-]+)\"")
_EQUAL_BACK: Final = re.compile(rf"\"(?P<name>[\w-]+)\"\s*[!=]=\s*{_WHO}")
_INDEX: Final = re.compile(rf"\b(?:local|var)\.(?P<map>\w+)\[\s*{_WHO}\s*\]")
_LOOKUP: Final = re.compile(rf"\blookup\(\s*(?:local|var)\.(?P<map>\w+)\s*,\s*{_WHO}")
_INLINE: Final = re.compile(rf"\{{(?P<body>[^{{}}]{{0,2000}})\}}\s*\[\s*{_WHO}\s*\]")
_LISTED: Final = re.compile(rf"\bcontains\(\s*\[(?P<list>[^\]]{{0,1000}})\]\s*,\s*{_WHO}")
_PATTERN: Final = re.compile(
    rf"\"(?:\$\{{path\.\w+\}}/)?(?P<head>[\w./-]*)\$\{{\s*{_WHO}\s*\}}(?P<tail>[\w./-]*)\""
)
_TEXT: Final = re.compile(r"\"([\w-]+)\"")
_KEY: Final = re.compile(r"\s*\"?([\w-]+)\"?\s*[=:]")
_MOST: Final = 1_000_000
_MOST_NAMES: Final = 30
_MOST_MAPS: Final = 40
"""Maps and file names of one root that are looked into, so that a hostile one ends soon."""


def in_blocks(text: str, start: int) -> Iterator[str]:
    """Yield the keys directly in the braces that open at ``start``."""
    depth, fresh, at = 0, True, start
    while at < len(text):
        char = text[at]
        if char == '"' and not fresh:
            end = text.find('"', at + 1)
            at = end if end >= 0 else len(text)
        elif char == "#" or text.startswith("//", at):
            end = text.find("\n", at)
            at = (end if end >= 0 else len(text)) - 1
        elif char in "{[(":
            depth += 1
        elif char in "}])":
            depth -= 1
            if depth <= 0:
                return
        elif depth == 1 and char in "\n,":
            fresh = True
            at += 1
            continue
        if depth == 1 and (char == "{" or (fresh and not char.isspace())):
            begin = at + 1 if char == "{" else at
            match = _KEY.match(text, begin)
            fresh = False
            if match is not None:
                yield match[1]
                at = match.end()
                continue
        at += 1


def _asks(texts: Mapping[str, str], files: Sequence[str]) -> Iterator[tuple[str, str, str]]:
    """Yield who names the environment, an environment it knows, and a file behind it."""
    whole = "\n".join(texts.values())
    if _WORKSPACE not in whole and "var." not in whole:
        return
    for pattern in (_EQUAL, _EQUAL_BACK):
        for found in pattern.finditer(whole):
            yield found["who"], found["name"], ""
    for found in _LISTED.finditer(whole):
        for name in _TEXT.findall(found["list"]):
            yield found["who"], name, ""
    for found in _INLINE.finditer(whole):
        for name in in_blocks("{" + found["body"] + "}", 0):
            yield found["who"], name, ""
    maps = {(m["map"], m["who"]) for p in (_INDEX, _LOOKUP) for m in p.finditer(whole)}
    for name, who in sorted(maps)[:_MOST_MAPS]:
        for start in re.finditer(rf"^[ \t]*{re.escape(name)}\s*=\s*\{{", whole, re.MULTILINE):
            yield from ((who, key, "") for key in in_blocks(whole, start.end() - 1))
        block = re.search(rf'^variable\s+"{re.escape(name)}"\s*\{{', whole, re.MULTILINE)
        default = re.compile(r"^\s*default\s*=\s*\{", re.MULTILINE)
        start_ = default.search(whole, block.end()) if block is not None else None
        if start_ is not None:
            yield from ((who, key, "") for key in in_blocks(whole, start_.end() - 1))
    shapes = {(m["head"], m["tail"], m["who"]) for m in _PATTERN.finditer(whole)}
    for head, tail, who in sorted(s for s in shapes if s[0] or s[1])[:_MOST_MAPS]:
        shape = re.compile(rf"(?:^|/){re.escape(head.lstrip('./'))}([\w-]+){re.escape(tail)}$")
        for file in files:
            match = shape.search(file)
            if match is not None:
                yield who, match[1], file


def _default(texts: Mapping[str, str], variable: str) -> str | None:
    block = re.compile(
        rf'^variable\s+"{re.escape(variable)}"\s*\{{(?:[^{{}}]|\{{[^{{}}]*\}}){{0,4000}}', re.M
    )
    for text in texts.values():
        found = block.search(text)
        if found is not None:
            given = re.search(r"^\s*default\s*=\s*\"([\w-]+)\"", found[0], re.MULTILINE)
            return given[1] if given is not None else None
    return None


def _from_code(place: Place, tree: Tree, files: Sequence[str]) -> Iterator[Found]:
    """Yield the environments the code of a root tells apart by itself."""
    texts: dict[str, str] = {}
    size = 0
    for file in files:
        if folders_of(file) != tuple(p for p in PurePosixPath(place.root).parts if p != "."):
            continue
        if file.lower().endswith(".tf"):
            text = tree.text(Path(file)) or ""
            size += len(text)
            if size > _MOST:
                break
            texts[file] = text
    by_who: dict[str, dict[str, list[str]]] = {}
    for who, name, file in _asks(texts, files):
        if name != "default":
            by_who.setdefault(who, {}).setdefault(name, []).append(file)
    for who, names in by_who.items():
        # Keys such as regions or sizes say nothing about environments.
        if len(names) > _MOST_NAMES or not any(is_known(n) for n in names):
            continue
        variable = who.removeprefix("var.")
        preset = None if who == _WORKSPACE else _default(texts, variable)
        for name, behind in names.items():
            yield Found(
                name,
                place,
                tuple(dict.fromkeys(f for f in behind if f)),
                "workspace" if who == _WORKSPACE else "setting",
                "" if who == _WORKSPACE else variable,
                current=name == preset,
            )


def _name_of(file: str) -> str | None:
    """Return the environment a variable file is for, by its name or its folder."""
    path = PurePosixPath(file)
    stem = path.name.removesuffix(".json").removesuffix(".tfvars")
    folders = folders_of(file)
    by_folder = folder_environment(folders)
    own = left_of(stem, _NOISE)
    if own is not None and is_known(own):
        return own
    if by_folder is not None:
        return by_folder[1]
    return own


def terraform_environments(tree: Tree, roots: Sequence[str]) -> list[Found]:
    """Return the environments of the Terraform roots in ``roots``."""
    if not roots:
        return []
    files = [f.as_posix() for f in tree.every() if ".terraform" not in f.parts]
    homes = {PurePosixPath(f).parent.as_posix() for f in files if f.lower().endswith(_CODE)}
    known = set(roots)
    out: list[Found] = []
    shared: dict[Place, list[str]] = {}
    for file in named_files(tree, *_VALUES):
        path = PurePosixPath(file)
        if ".terraform" in path.parts:
            continue
        home = nearest(file, homes)
        if home is not None and home not in known:
            continue  # a module's own example; nothing loads it
        targets = [home] if home is not None else beside(file, roots)
        if home == path.parent.as_posix() and _is_automatic(path.name):
            continue
        name = _name_of(file)
        for root in targets:
            if name is None or name.lower() in SHARED:
                if name is not None:
                    shared.setdefault(Place("terraform", root), []).append(file)
            else:
                out.append(Found(name, Place("terraform", root), (file,)))
    out = with_shared(out, shared)
    for root in roots:
        out += _from_code(Place("terraform", root), tree, files)
    return out


def _is_automatic(name: str) -> bool:
    """Whether Terraform loads a file of this name by itself from the root's own folder."""
    return name in ("terraform.tfvars", "terraform.tfvars.json") or name.endswith(
        (".auto.tfvars", ".auto.tfvars.json")
    )
