"""Environments of ARM and Bicep templates: parameter files and a parameter that names one."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from pathlib import Path, PurePosixPath
from typing import Final

from stackweight.environments.found import (
    Found,
    Place,
    beside,
    folders_of,
    named_files,
    with_shared,
)
from stackweight.environments.names import (
    SHARED,
    folder_environment,
    is_known,
    left_of,
    words_of,
)
from stackweight.environments.terraform import SETTING_NAMES
from stackweight.ingest.tree import Tree
from stackweight.models.parsed_stack import Framework
from stackweight.parsers.azure.arm.reader import JsonError, read_json
from stackweight.parsers.azure.parameters import is_parameter_file

__all__ = ["azure_environments"]

_MARKS: Final = frozenset({"parameters", "parameter", "params", "param"})
_NOISE: Final = _MARKS | {"azuredeploy", "main", "template", "deploy", "arm", "bicep"}
_USING: Final = re.compile(r"^[ \t]*using[ \t]+'([^']+)'", re.MULTILINE)
_BICEP: Final = re.compile(
    r"@allowed\(\s*\[(?P<list>[^\]]{0,1000})\]\s*\)(?P<between>(?:\s*@[^\n]*\n)*\s*)"
    r"param[ \t]+(?P<name>\w+)[ \t]+string(?:[ \t]*=[ \t]*'(?P<preset>[\w-]+)')?"
)
_WORD: Final = re.compile(r"'([\w-]+)'")


def _using(file: str, text: str) -> str | None:
    """Return the template a ``.bicepparam`` file says it is for, from the top of the stack."""
    match = _USING.search(text)
    if match is None or ":" in match[1]:
        return None
    parts = list(PurePosixPath(file).parent.parts)
    for part in match[1].split("/"):
        if part == "..":
            if not parts:
                return None
            parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    return "/".join(parts)


def _targets(tree: Tree, file: str, roots: Sequence[str]) -> list[str]:
    text = tree.text(Path(file))
    if text is None:
        return []
    if file.lower().endswith(".bicepparam"):
        target = _using(file, text)
        return [r for r in roots if r == target] if target is not None else _near(file, roots)
    if "parameters" not in text.lower():
        return []
    try:
        data = read_json(text)
    except (JsonError, RecursionError):
        return []
    return _near(file, roots) if is_parameter_file(data) else []


def _near(file: str, roots: Sequence[str]) -> list[str]:
    for parent in PurePosixPath(file).parents:
        here = [r for r in roots if PurePosixPath(r).parent == parent]
        if here:
            said = PurePosixPath(file).name.lower()
            return [r for r in here if said.startswith(PurePosixPath(r).stem.lower())] or here
    return beside(file, roots)


def _settings(text: str, *, bicep: bool) -> Iterator[tuple[str, list[str], str | None]]:
    if bicep:
        for m in _BICEP.finditer(text):
            if m["name"].lower() in SETTING_NAMES:
                yield m["name"], _WORD.findall(m["list"]), m["preset"]
        return
    if "allowedValues" not in text:
        return
    try:
        data = read_json(text)
    except (JsonError, RecursionError):
        return
    given = data.get("parameters") if isinstance(data, dict) else None
    for name, body in given.items() if isinstance(given, dict) else ():
        values = body.get("allowedValues") if isinstance(body, dict) else None
        if name.lower() in SETTING_NAMES and isinstance(values, list):
            preset = body.get("defaultValue")
            yield str(name), [str(v) for v in values], preset if isinstance(preset, str) else None


def azure_environments(tree: Tree, framework: Framework, roots: Sequence[str]) -> list[Found]:
    """Return the environments of the ARM or Bicep templates in ``roots``."""
    out: list[Found] = []
    if not roots:
        return out
    shared: dict[Place, list[str]] = {}
    for file in named_files(tree, ".json", ".jsonc", ".bicepparam"):
        path = PurePosixPath(file)
        for root in _targets(tree, file, roots):
            stem = PurePosixPath(root).stem
            if file.startswith(root.removesuffix(PurePosixPath(root).suffix)) and path.name in (
                f"{stem}.bicepparam",
                f"{stem}.parameters.json",
            ):
                continue  # read by itself
            words = {stem.lower(), *(w.lower() for w in words_of(stem))}
            own = left_of(path.stem, _NOISE | words)
            by_folder = folder_environment(folders_of(file))
            name = own if own is not None and (is_known(own) or by_folder is None) else None
            name = name or (by_folder[1] if by_folder is not None else None)
            if name is None:
                continue
            if name.lower() in SHARED:
                shared.setdefault(Place(framework, root), []).append(file)
            else:
                out.append(Found(name, Place(framework, root), (file,)))
    out = with_shared(out, shared)
    for root in roots:
        text = tree.text(Path(root)) or ""
        for setting, names, preset in _settings(text, bicep=framework == "bicep"):
            if any(is_known(n) for n in names):
                out += [
                    Found(n, Place(framework, root), (root,), "setting", setting,
                          current=n == preset)
                    for n in names
                ]  # fmt: skip
    return out
