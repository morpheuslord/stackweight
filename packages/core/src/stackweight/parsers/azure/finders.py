"""Find the root templates of a stack: those that no other file of the stack deploys."""

from __future__ import annotations

import re
import string
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Final

from stackweight.ingest.tree import Tree
from stackweight.parsers.azure.arm.reader import JsonError, read_json
from stackweight.parsers.azure.arm.template import template_scope

__all__ = ["find_arm", "find_bicep", "is_compiled_bicep", "is_written_by"]

_SCHEMA: Final = re.compile(r"deploymentTemplate\.json", re.IGNORECASE)
_JSON_END: Final = re.compile(r"\.json\b", re.IGNORECASE)
_PATH_MARKS: Final = "./ -_" + string.ascii_letters + string.digits
_LONGEST_PATH: Final = 400
_PIECE: Final = re.compile(r"'''|'(?:[^'\\\n]|\\.)*'|//|/\*")
"""What decides whether ``//`` and ``/*`` start a comment: they do not inside a string."""
_USES: Final = re.compile(
    r"^[ \t]*(?:module\s+\w+|import\s[^'\n]*?from|import\s+\{[^}]{0,4000}\}\s*from|\}\s*from"
    r"|using|extends)\s+'([^'$]+)'",
    re.MULTILINE,
)
_DEPLOYS: Final = re.compile(r"^[ \t]*(?:resource|module)\s+\w+\s+'", re.MULTILINE)
_LINKED_FOLDERS: Final = frozenset(
    {"nested", "nestedtemplates", "nestedtemplate", "linked", "linkedtemplates", "nested_templates"}
)


def find_bicep(tree: Tree) -> list[Path]:
    """Return the Bicep files that deploy something and that no other one uses.

    The JSON a file compiles to is claimed, so it is not read a second time as a template. So
    are the ARM templates that a file deploys as modules, with those they link to.
    """
    texts = {p: _without_comments(t) for p in tree.files(".bicep") if (t := tree.text(p))}
    used = {p: _targets(p, _USES.findall(t)) & texts.keys() for p, t in texts.items()}
    roots = _unused(used)
    found = [p for p in roots if _DEPLOYS.search(texts[p])]
    tree.claim(_compiled(tree, texts.keys()))
    modules = {t for p, text in texts.items() for t in _targets(p, _USES.findall(text))}
    tree.claim(_json_modules(tree, modules))
    return found


def find_arm(tree: Tree) -> list[Path]:
    """Return the ARM templates that no other template links to."""
    return _unused(_links(_templates(tree)))


def _templates(tree: Tree) -> dict[Path, str]:
    texts: dict[Path, str] = {}
    for path in tree.files(".json", ".jsonc"):
        text = tree.text(path)
        if text and _SCHEMA.search(text) and _is_template(text):
            texts[path] = text
    return texts


def _json_modules(tree: Tree, modules: set[Path]) -> set[Path]:
    """Return the JSON templates among ``modules`` and everything they link to."""
    found = {m for m in modules if m.suffix.lower() in (".json", ".jsonc")}
    if not found:
        return found
    links = _links(_templates(tree))
    pending = list(found)
    while pending:
        for target in links.get(pending.pop(), ()):
            if target not in found:
                found.add(target)
                pending.append(target)
    return found


def _without_comments(text: str) -> str:
    out: list[str] = []
    at = 0
    while (match := _PIECE.search(text, at)) is not None:
        mark, end = match[0], match.end()
        if mark == "//":
            out.append(text[at : match.start()])
            end = text.find("\n", end)
        elif mark == "/*":
            out.append(text[at : match.start()])
            end = text.find("*/", end)
            end = end + 2 if end >= 0 else end
        else:
            if mark == "'''":
                end = text.find("'''", end)
                end = end + 3 if end >= 0 else end
            out.append(text[at:end] if end >= 0 else text[at:])
        if end < 0:
            return "".join(out)
        at = end
    return "".join([*out, text[at:]])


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
        for name in _json_names(text):
            parts = PurePosixPath(name.lstrip("./ ")).parts
            out[path].update(by_end.get(parts, ()))
            ends = (path.parent.joinpath(*parts[start:]) for start in range(len(parts)))
            out[path].update(e for e in ends if e in templates)
        for depth, part in enumerate(path.parts[:-1]):
            if part.lower() in _LINKED_FOLDERS:
                for above in by_folder.get(Path(*path.parts[:depth]), ()):
                    out[above].add(path)
    return {path: found - {path} for path, found in out.items()}


def _json_names(text: str) -> set[str]:
    """Return everything in a text that looks like the path of a JSON file."""
    out = set()
    for match in _JSON_END.finditer(text):
        before = text[max(0, match.start() - _LONGEST_PATH) : match.start()]
        path = before[len(before.rstrip(_PATH_MARKS)) :]
        if path:
            out.add(path + match[0])
    return out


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
