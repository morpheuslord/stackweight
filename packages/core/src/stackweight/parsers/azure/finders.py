"""Find the root templates of a stack: those that no other file of the stack deploys."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Final

from stackweight.ingest.tree import Tree
from stackweight.parsers.azure.arm.reader import JsonError, read_json
from stackweight.parsers.azure.arm.template import template_scope

__all__ = ["find_arm", "find_bicep", "is_compiled_bicep", "is_written_by"]

_SCHEMA: Final = re.compile(r"deploymentTemplate\.json", re.IGNORECASE)
_JSON_NAME: Final = re.compile(r"[\w./ -]*[\w-]\.json\b", re.IGNORECASE)
_COMMENTS: Final = re.compile(r"^\s*//[^\n]*|/\*.*?\*/", re.DOTALL | re.MULTILINE)
_USES: Final = re.compile(
    r"^\s*(?:module\s+\w+|import\s[^'\n]*?from|import\s+\{[^}]*\}\s*from|\}\s*from|using|extends)"
    r"\s+'([^'$]+)'",
    re.MULTILINE,
)
_DEPLOYS: Final = re.compile(r"^\s*(?:resource|module)\s+\w+\s+'", re.MULTILINE)
_LINKED_FOLDERS: Final = frozenset(
    {"nested", "nestedtemplates", "nestedtemplate", "linked", "linkedtemplates", "nested_templates"}
)


def find_bicep(tree: Tree) -> list[Path]:
    """Return the Bicep files that deploy something and that no other one uses.

    The JSON a file compiles to is claimed, so it is not read a second time as a template.
    """
    texts = {p: _COMMENTS.sub("", t) for p in tree.files(".bicep") if (t := tree.text(p))}
    used = {p: _targets(p, _USES.findall(t)) & texts.keys() for p, t in texts.items()}
    roots = _unused(used)
    found = [p for p in roots if _DEPLOYS.search(texts[p])]
    tree.claim(_compiled(tree, texts.keys()))
    return found


def find_arm(tree: Tree) -> list[Path]:
    """Return the ARM templates that no other template links to."""
    texts: dict[Path, str] = {}
    for path in tree.files(".json", ".jsonc"):
        text = tree.text(path)
        if text and _SCHEMA.search(text) and _is_template(text):
            texts[path] = text
    return _unused(_links(texts))


def _is_template(text: str) -> bool:
    try:
        return template_scope(read_json(text)) is not None
    except (JsonError, RecursionError):
        # Broken JSON that names the schema is still the person's template; the parser says
        # what is wrong with it.
        head = text[: text.find("{") + 400]
        return '"$schema"' in head and _SCHEMA.search(head) is not None


def _targets(file: Path, references: Iterable[str]) -> set[Path]:
    """Return local references as paths from the stack root."""
    out = set()
    for reference in references:
        if ":" in reference:  # br:, ts: and the like are not files
            continue
        parts = [] if reference.startswith("/") else list(file.parent.parts)
        for part in reference.replace("\\", "/").split("/"):
            if part == "..":
                if parts:
                    parts.pop()
            elif part not in ("", "."):
                parts.append(part)
        target = Path(*parts)
        if target != file:
            out.add(target)
    return out


def _links(templates: Mapping[Path, str]) -> dict[Path, set[Path]]:
    """Return the templates each template names in its text.

    An address names a template when the template's path ends with it, or when the end of the
    address is a path below the folder of the template that links. Links are often built from
    pieces (``concat(base, 'nested/', name, '.json')``), so a template in a folder called
    ``nestedtemplates`` counts as linked by the templates in the folder above.
    """
    by_end: dict[tuple[str, ...], list[Path]] = {}
    by_folder: dict[Path, list[Path]] = {}
    for path in templates:
        by_folder.setdefault(path.parent, []).append(path)
        for start in range(len(path.parts) - 1):
            by_end.setdefault(path.parts[start:], []).append(path)
    out: dict[Path, set[Path]] = {p: set() for p in templates}
    for path, text in templates.items():
        for name in set(_JSON_NAME.findall(text)):
            parts = PurePosixPath(name.lstrip("./ ")).parts
            out[path].update(by_end.get(parts, ()))
            ends = (path.parent.joinpath(*parts[start:]) for start in range(len(parts)))
            out[path].update(e for e in ends if e in templates)
        for depth, part in enumerate(path.parts[:-1]):
            if part.lower() in _LINKED_FOLDERS:
                for above in by_folder.get(Path(*path.parts[:depth]), ()):
                    out[above].add(path)
    return {path: found - {path} for path, found in out.items()}


def _unused(uses: Mapping[Path, set[Path]]) -> list[Path]:
    """Return the files nothing uses, and one of each group that only uses itself."""
    called = {t for targets in uses.values() for t in targets}
    roots = [p for p in uses if p not in called]
    reached = set(roots)
    pending = list(roots)
    while pending:
        for target in uses.get(pending.pop(), ()):
            if target not in reached:
                reached.add(target)
                pending.append(target)
    return [*roots, *(p for p in uses if p not in reached)]


def is_written_by(stem: str, name: str, text: str) -> bool:
    """Whether a JSON template next to ``<stem>.bicep`` is the same template once more.

    Bicep gives its output the name of the file. A repository often keeps the output of
    ``main.bicep`` under another name, such as ``azuredeploy.json``; that one has to say that
    Bicep wrote it.
    """
    if name.lower() == f"{stem.lower()}.json":
        return _SCHEMA.search(text[:4000]) is not None
    return stem.lower() == "main" and is_compiled_bicep(text)


def _compiled(tree: Tree, sources: Iterable[Path]) -> list[Path]:
    """Return the JSON files that Bicep files of the same folder compile to."""
    folders: dict[Path, set[str]] = {}
    for path in sources:
        folders.setdefault(path.parent, set()).add(path.stem.lower())
    out = []
    for path in tree.files(".json"):
        stems = folders.get(path.parent)
        if stems and (path.stem.lower() in stems or "main" in stems):
            text = tree.text(path)
            if text and any(is_written_by(stem, path.name, text) for stem in stems):
                out.append(path)
    return out


def is_compiled_bicep(text: str) -> bool:
    """Whether a template says that Bicep wrote it."""
    head = text[:4000]
    return "_generator" in head and re.search(r'"name"\s*:\s*"bicep"', head) is not None
