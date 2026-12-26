"""Environments of CloudFormation and SAM templates, and the stages of CDK apps."""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any, Final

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
    known_word,
    left_of,
    matches,
    words_of,
)
from stackweight.environments.terraform import SETTING_NAMES
from stackweight.ingest.tree import Tree
from stackweight.parsers.cloudformation.parameters import (
    DEFAULT_SECTION,
    ParameterFileError,
    conventional_files,
    read_parameters,
)

__all__ = ["cdk_environments", "stage_of", "template_environments"]

_ENDINGS: Final = (".json", ".yaml", ".yml", ".template")
_MARKS: Final = frozenset({"parameters", "parameter", "params", "param"})
_NOISE: Final = _MARKS | {"cfn", "cloudformation", "template", "stack", "config", "configuration"}
_FOLDERS: Final = _MARKS | {"config", "configs", "configuration", "env", "envs", "environments"}
_ALLOWED: Final = re.compile(
    r"^(?P<pad>[ \t]+)(?P<name>\w+):[ \t]*(?:#.*)?\n"
    r"(?P<body>(?:(?P=pad)[ \t]+.*\n|[ \t]*\n){1,60})",
    re.MULTILINE,
)
_LIST: Final = re.compile(
    r"AllowedValues:[ \t]*(?:\[(?P<inline>[^\]]{0,1000})\]|"
    r"\n(?P<lines>(?:[ \t]*-[ \t]*.+\n?){1,40}))"
)
_DEFAULT: Final = re.compile(r"^\s*Default:[ \t]*['\"]?([\w-]+)", re.MULTILINE)
_WORD: Final = re.compile(r"\w[\w-]*")
_LARGEST_CONFIG: Final = 1_000_000
_MOST_CHECKED: Final = 20
"""Names of a parameter file that are looked for in a template."""
_MOST_PAIRS: Final = 2000
"""Files and templates that are compared, so that a hostile upload ends soon."""


def _allowed(text: str) -> Iterator[tuple[str, list[str], str | None]]:
    """Yield each parameter that names an environment, the values it takes and its default."""
    if text.lstrip()[:1] == "{":
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            return
        given = data.get("Parameters") if isinstance(data, dict) else None
        for name, body in given.items() if isinstance(given, dict) else ():
            values = body.get("AllowedValues") if isinstance(body, dict) else None
            if name.lower() in SETTING_NAMES and isinstance(values, list):
                preset = body.get("Default")
                yield name, [str(v) for v in values], str(preset) if preset else None
        return
    start = re.search(r"^Parameters:", text, re.MULTILINE)
    if start is None:
        return
    after = re.compile(r"^\w", re.MULTILINE).search(text, start.end())
    part = text[start.end() : after.start() if after else len(text)].lstrip("\r\n") + "\n"
    for found in _ALLOWED.finditer(part.replace("\r\n", "\n")):
        listed = _LIST.search(found["body"])
        if found["name"].lower() not in SETTING_NAMES or listed is None:
            continue
        said = listed["inline"] if listed["inline"] is not None else listed["lines"]
        preset = _DEFAULT.search(found["body"])
        yield (
            found["name"],
            _WORD.findall(said.replace("\n-", "\n ")),
            preset[1] if preset else None,
        )


def _sections(tree: Tree, template: str) -> Iterator[Found]:
    """Yield the environments of the ``samconfig.toml`` beside a template."""
    folder = PurePosixPath(template).parent
    config = (folder / "samconfig.toml").as_posix()
    text = tree.text(Path(config))
    if text is None or len(text) > _LARGEST_CONFIG:
        return
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError):
        return
    place = Place("cloudformation", template)
    names = [
        name
        for name, commands in data.items()
        if isinstance(commands, Mapping) and {"deploy", "global"} & commands.keys()
    ]
    if names != [DEFAULT_SECTION]:
        for name in names:
            current = name == DEFAULT_SECTION
            yield Found(name, place, (config,), "section", current=current)


def _values(tree: Tree, file: str) -> list[re.Pattern[str]]:
    """Return a pattern for each parameter a file has a value for; none for another file."""
    try:
        names = read_parameters(tree.base / file)
    except ParameterFileError:
        return []
    return [re.compile(rf"\b{re.escape(n)}\b") for n in list(names)[:_MOST_CHECKED]]


def _fits(names: Sequence[re.Pattern[str]], template: str) -> bool:
    """Whether a file holds values for parameters that a template has."""
    known = sum(n.search(template) is not None for n in names)
    return known > 0 and known * 2 >= len(names)


def template_environments(tree: Tree, roots: Sequence[str]) -> list[Found]:
    """Return the environments of the templates in ``roots``."""
    out: list[Found] = []
    if not roots:
        return out
    taken = set(roots)
    pairs = 0
    automatic = {
        r: {p.relative_to(tree.base).as_posix() for p in conventional_files(tree.base / r)}
        for r in roots
    }
    shared: dict[Place, list[str]] = {}
    for file in named_files(tree, *_ENDINGS):
        path = PurePosixPath(file)
        marked = _MARKS & {w.lower() for w in words_of(path.stem)}
        if file in taken or not (marked or _FOLDERS & {f.lower() for f in folders_of(file)[-2:]}):
            continue
        near = _near(file, roots)
        given = _values(tree, file) if near and pairs < _MOST_PAIRS else []
        pairs += len(near)
        for root in near if given else ():
            if file in automatic[root]:
                continue
            stem = PurePosixPath(root).name.partition(".")[0]
            own = left_of(path.stem, _NOISE | {stem.lower(), *(w.lower() for w in words_of(stem))})
            by_folder = folder_environment(folders_of(file))
            name = own if own is not None and (is_known(own) or by_folder is None) else None
            name = name or (by_folder[1] if by_folder is not None else None)
            if name is None or not _fits(given, tree.text(Path(root)) or ""):
                continue
            if name.lower() in SHARED:
                shared.setdefault(Place("cloudformation", root), []).append(file)
            else:
                out.append(Found(name, Place("cloudformation", root), (file,)))
    out = with_shared(out, shared)
    for root in roots:
        out += _sections(tree, root)
        for setting, names, preset in _allowed(tree.text(Path(root)) or ""):
            if any(is_known(n) for n in names):
                place = Place("cloudformation", root)
                out += [
                    Found(n, place, (root,), "setting", setting, current=n == preset) for n in names
                ]
    return out


def _near(file: str, roots: Sequence[str]) -> list[str]:
    """Return the templates a parameter file is for: those of its folder, or of one above."""
    for parent in PurePosixPath(file).parents:
        here = [r for r in roots if PurePosixPath(r).parent == parent]
        if here:
            words = {w.lower() for w in words_of(PurePosixPath(file).stem)}
            named = [
                r
                for r in here
                if {w.lower() for w in words_of(PurePosixPath(r).name.partition(".")[0])} <= words
            ]
            return named or here
    return beside(file, roots)


# -- CDK ---------------------------------------------------------------------------------------


def stage_of(artifact: str, body: Mapping[str, Any]) -> str | None:
    """Return the environment an artifact of a cloud assembly is of: a stage, or a stack's word."""
    properties = body.get("properties")
    properties = properties if isinstance(properties, Mapping) else {}
    if body.get("type") == "cdk:cloud-assembly":
        folder = str(properties.get("directoryName") or artifact)
        name = str(properties.get("displayName") or folder.removeprefix("assembly-"))
        return known_word(name) or name.rpartition("/")[2].rpartition("-")[2]
    if body.get("type") == "aws:cloudformation:stack":
        return known_word(str(properties.get("stackName") or artifact))
    return None


def cdk_environments(tree: Tree, roots: Sequence[str]) -> list[Found]:
    """Return the stages of the synthesised apps in ``roots``, and those only cdk.json knows."""
    out: list[Found] = []
    manifests = [f for f in named_files(tree, "manifest.json")]
    for root in roots:
        place = Place("cdk", root)
        inside = [f for f in manifests if root == "." or f.startswith(f"{root}/")]
        found: list[Found] = []
        for file in inside:
            for name, body in _artifacts(tree.text(Path(file))).items():
                stage = stage_of(name, body) if isinstance(body, Mapping) else None
                if stage is not None:
                    found.append(Found(stage, place, (file,), "stage", current=True))
        out += found
        config = "cdk.json" if root == "." else f"{root}/cdk.json"
        out += [
            Found(n, place, (config,), "unread", why=why)
            for n, why in _contexts(tree.text(Path(config)))
            if not any(matches(n, f.name) for f in found)
        ]
    return out


def _artifacts(text: str | None) -> Mapping[str, Any]:
    try:
        data = json.loads(text or "")
    except (ValueError, RecursionError):
        return {}
    found = data.get("artifacts") if isinstance(data, dict) else None
    return found if isinstance(found, dict) else {}


def _contexts(text: str | None) -> Iterator[tuple[str, str]]:
    """Yield the environments in the context of ``cdk.json``, which only a synth can use."""
    try:
        data = json.loads(text or "")
    except (ValueError, RecursionError):
        return
    context = data.get("context") if isinstance(data, dict) else None
    if not isinstance(context, dict):
        return
    places = [context, *(v for k, v in context.items() if k.lower() in ("environments", "envs"))]
    for values in places:
        for name, body in values.items() if isinstance(values, dict) else ():
            if isinstance(body, dict) and is_known(name):
                yield name, "cdk synth puts its values into cdk.out: run it for this environment"
