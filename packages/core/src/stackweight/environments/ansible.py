"""Environments of Ansible roots: inventories, host groups and files of variables."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from pathlib import Path, PurePosixPath
from typing import Final

from stackweight.environments.found import Found, Place, nearest
from stackweight.environments.names import is_known, known_word, left_of
from stackweight.ingest.tree import Tree

__all__ = ["ansible_environments"]

_INVENTORY_FOLDERS: Final = frozenset(
    {"inventory", "inventories", "environments", "environment", "envs", "env"}
)
_NOISE: Final = frozenset({"hosts", "host", "inventory", "inventories", "ansible", "vars", "main"})
_ENDINGS: Final = ("", ".ini", ".yml", ".yaml", ".cfg")
_YAML: Final = (".yml", ".yaml")
_VARIABLES: Final = frozenset({"group_vars", "host_vars"})
_TEMPLATED: Final = re.compile(
    r"(?<![\w./-])(?P<head>[\w./-]{0,200})\{\{\s*(?P<who>\w+)\s*(?:\|\s*default\(\s*['\"](?P<preset>[\w-]+)['\"]"
    r"[^}]{0,40}\)\s*)?\}\}(?P<tail>[\w./-]*\.(?:ya?ml|json))"
)
_SECTION: Final = re.compile(r"^\[([\w-]+)(?::\w+)?\]", re.MULTILINE)
_YAML_KEY: Final = re.compile(r"^\s+([\w-]+):\s*$", re.MULTILINE)
_LARGEST: Final = 300_000
_MOST_PATHS: Final = 40
"""Templated paths of one root that are looked into."""


def _below(path: str, root: str) -> tuple[str, ...]:
    parts = PurePosixPath(path).parts
    return parts if root == "." else parts[len(PurePosixPath(root).parts) :]


def _joined(root: str, parts: Sequence[str]) -> str:
    return "/".join(parts) if root == "." else "/".join((root, *parts))


def _inventories(root: str, files: Sequence[str]) -> Iterator[tuple[str, str, str]]:
    """Yield each environment's name, the place of its inventory, and a file of it."""
    folders: dict[str, bool] = {}
    for file in files:
        parts = _below(file, root)
        name = parts[-1]
        at = next((n for n, p in enumerate(parts[:-1]) if p in _INVENTORY_FOLDERS), None)
        ending = PurePosixPath(name).suffix
        if at is None:
            if len(parts) == 1 and ending in _ENDINGS:
                own = left_of(name.removesuffix(ending), _NOISE)
                words = re.split(r"[-_.]", name)
                if own is not None and is_known(own) and {"hosts", "inventory"} & set(words):
                    yield own, file, file
            continue
        rest = parts[at + 1 :]
        if rest[0] in _VARIABLES or len(rest) == 1:
            own = left_of(name.removesuffix(ending), _NOISE) if len(rest) == 1 else None
            if own is not None and ending in _ENDINGS:
                yield own, file, file
            continue
        whole = _joined(root, parts[: at + 2])
        if whole not in folders:
            inside = (f for f in files if f.startswith(f"{whole}/"))
            folders[whole] = any(_is_inventory(f, whole) for f in inside)
        if folders[whole]:
            yield rest[0], whole, file


def _is_inventory(file: str, folder: str) -> bool:
    rest = PurePosixPath(file.removeprefix(f"{folder}/")).parts
    if rest[0] in _VARIABLES:
        return True
    stem = PurePosixPath(rest[-1])
    return stem.suffix in _ENDINGS and stem.stem.lower() in ("hosts", "inventory")


def _groups(root: str, files: Sequence[str], tree: Tree) -> Iterator[tuple[str, str]]:
    """Yield the environments that are groups of hosts, with the file of their variables."""
    texts = [
        text
        for file in files
        if _inventory_like(_below(file, root))
        and (text := tree.text(Path(file))) is not None
        and len(text) < _LARGEST
    ]
    known = {n for t in texts for n in (*_SECTION.findall(t), *_YAML_KEY.findall(t))}
    for file in files:
        parts = _below(file, root)
        if "group_vars" not in parts[:-1]:
            continue
        at = parts.index("group_vars")
        own = parts[at + 1]
        own = own.removesuffix(PurePosixPath(own).suffix)
        if is_known(own) and own in known:
            yield own, file


def _inventory_like(parts: Sequence[str]) -> bool:
    stem = PurePosixPath(parts[-1])
    if stem.suffix not in _ENDINGS or _VARIABLES & set(parts):
        return False
    return stem.stem in ("hosts", "inventory") or bool(_INVENTORY_FOLDERS & set(parts[:-1]))


def _by_variable(
    root: str, files: Sequence[str], tree: Tree
) -> Iterator[tuple[str, str, str, bool]]:
    """Yield names that fill a templated path of variables: the name, variable, file, default."""
    asked: set[tuple[str, str, str, str]] = set()
    for file in files:
        parts = _below(file, root)
        if not file.endswith(_YAML) or _VARIABLES & set(parts) or "vars" in parts[:-1]:
            continue
        text = tree.text(Path(file))
        if text is None or "{{" not in text or len(text) > _LARGEST:
            continue
        for m in _TEMPLATED.finditer(text):
            asked.add((m["head"].lstrip("./"), m["who"], m["tail"], m["preset"] or ""))
    for head, who, tail, preset in sorted(asked)[:_MOST_PATHS]:
        shape = re.compile(rf"(?:^|/){re.escape(head)}([\w-]+){re.escape(tail)}$")
        fits = [
            (found[1], f)
            for f in files
            if (found := shape.search(f)) is not None and "roles" not in _below(f, root)[:-1]
        ]
        fits = [(name, f) for name, f in fits if known_word(name) is not None]
        if fits:
            yield from ((name, who, file, name == preset) for name, file in fits)


def ansible_environments(tree: Tree, roots: Sequence[str]) -> list[Found]:
    """Return the environments of the Ansible roots in ``roots``."""
    by_root: dict[str, list[str]] = {r: [] for r in roots}
    if roots:
        for path in tree.every():
            home = nearest(path.as_posix(), by_root)
            if home is not None:
                by_root[home].append(path.as_posix())
    out: list[Found] = []
    for root, files in by_root.items():
        place = Place("ansible", root)
        files.sort()
        places: dict[str, str] = {}
        for name, where, file in _inventories(root, files):
            places.setdefault(name, where)
            out.append(Found(name, place, (file,), "inventory", where))
        out += [
            Found(name, place, (file,), "group", name)
            for name, file in _groups(root, files, tree)
            if name not in places
        ]
        out += [
            Found(name, place, (file,), "setting", who, current=current)
            for name, who, file, current in _by_variable(root, files, tree)
        ]
    return out
