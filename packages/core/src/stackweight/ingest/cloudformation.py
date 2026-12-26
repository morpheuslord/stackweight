"""Find CDK apps and CloudFormation templates.

A CDK app is a directory with a ``cdk.json``, or a cloud assembly (``cdk.out``) on its own.
Every file of its assembly belongs to it. Any other file that is a template is a root,
unless another template nests or includes it.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any, Final

from stackweight.ingest.tree import Tree
from stackweight.parsers.cloudformation.loader import TemplateError, parse_template
from stackweight.parsers.cloudformation.mappings import as_mapping

__all__ = ["cdk_roots", "is_template", "template_roots"]

TEMPLATE_SUFFIXES: Final = (".yaml", ".yml", ".json", ".template")
_NOT_SOURCE: Final = frozenset({"node_modules", "site-packages", ".venv", "venv"})
_BUILD: Final = ".aws-sam"
_VERSION: Final = "AWSTemplateFormatVersion"
_AWS_TYPE: Final = re.compile(r"""["']?Type["']?\s*:\s*["']?(?:AWS|Alexa|Custom)::""")
_YAML_HEAD: Final = re.compile(r"^[\"']?(AWSTemplateFormatVersion|Resources)[\"']?\s*:", re.M)
_JSON_HEAD: Final = re.compile(r"\"?Resources\"?\s*:\s*\{")
_CONFLICT: Final = re.compile(r"\A\s*<{7}[^\n]*\n")
_NAMES_FILES: Final = ("TemplateURL", "Location")
# Tried only where a path starts: a long one that names no template would take minutes otherwise.
_FILE_NAME: Final = re.compile(
    r"(?<![A-Za-z0-9_./-])([A-Za-z0-9_./-]*[A-Za-z0-9_-]\.(?:ya?ml|json|template))\b"
)
_FILLED: Final = re.compile(r"\$\{([A-Za-z0-9]+)\}")
_MAX_NESTING: Final = 20
_ASSEMBLY: Final = re.compile(r'"(?:aws:cloudformation:stack|cdk:cloud-assembly)"')


def cdk_roots(tree: Tree) -> list[Path]:
    """Return the directories of CDK apps, and claim the files of their assemblies."""
    assemblies = {
        path.parent
        for path in _sources(tree, "manifest.json")
        if path.name == "manifest.json" and _is_assembly(path, tree.text(path))
    }
    outer = {d for d in assemblies if assemblies.isdisjoint(d.parents)}
    apps = {path.parent for path in _sources(tree, "cdk.json") if path.name == "cdk.json"}
    roots = set(apps)
    for directory in outer:
        owner = next((p for p in (directory, *directory.parents) if p in apps), None)
        if owner is None:
            roots.add(directory.parent if directory.name == "cdk.out" else directory)
    if roots:
        tree.claim([f for f in tree.files() if not outer.isdisjoint(f.parents)])
        tree.claim(list(tree.files("cdk.json", "cdk.context.json")))
    return sorted(roots, key=Path.as_posix)


def _is_assembly(path: Path, text: str | None) -> bool:
    if text is None or '"artifacts"' not in text:
        return False
    # A broken manifest in a cdk.out still counts, so that the parser can say so.
    return path.parent.name == "cdk.out" or _ASSEMBLY.search(text) is not None


def template_roots(tree: Tree) -> list[Path]:
    """Return the templates that no other template of the stack nests or includes."""
    found = [p for p in _sources(tree, *TEMPLATE_SUFFIXES) if is_template(tree.text(p))]
    # "sam build" copies the template into .aws-sam; the copy counts only on its own.
    own = [p for p in found if _BUILD not in p.parts]
    templates = own or found
    nested = _nested(tree, templates)
    roots = [p for p in templates if p not in nested]
    # Templates that only nest each other in a circle have no root; keep them visible.
    return sorted(roots or templates, key=Path.as_posix)


def _sources(tree: Tree, *suffixes: str) -> Iterator[Path]:
    for path in tree.files(*suffixes):
        if not _NOT_SOURCE.intersection(path.parts):
            yield path


def is_template(text: str | None) -> bool:
    """Whether a file's text is a template: a cheap look at its text, then at its shape."""
    if text is None or ("Resources" not in text and _VERSION not in text):
        return False
    text = _CONFLICT.sub("", text, count=1)  # the parser says what it found instead
    if text.lstrip()[:1] != "{":
        heads = {m[1] for m in _YAML_HEAD.finditer(text)}
        return _VERSION in heads or ("Resources" in heads and bool(_AWS_TYPE.search(text)))
    if _VERSION not in text and not _AWS_TYPE.search(text):
        return False
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        # Broken JSON still counts, so that the parser can say what is wrong with it.
        return _VERSION in text or _JSON_HEAD.search(text) is not None
    if not isinstance(data, dict):
        return False
    resources = data.get("Resources")
    return _VERSION in data or (
        isinstance(resources, dict) and any(_is_resource(n, r) for n, r in resources.items())
    )


def _is_resource(name: str, body: object) -> bool:
    if name.startswith("Fn::"):  # a loop, or an included file
        return True
    kind = str(body.get("Type")) if isinstance(body, dict) else ""
    return kind.startswith(("AWS::", "Alexa::", "Custom::"))


def _nested(tree: Tree, templates: Iterable[Path]) -> set[Path]:
    """Return the templates that others name in ``TemplateURL`` or an include."""
    listed = list(templates)
    by_name: dict[str, list[Path]] = {}
    for path in listed:
        by_name.setdefault(path.name, []).append(path)
    nested: set[Path] = set()
    for path in listed:
        text = tree.text(path) or ""
        for name in _files_named(text):
            target = _match(name, path, by_name)
            if target is not None and target != path:
                nested.add(target)
    return nested


def _files_named(text: str) -> set[str]:
    """Return the file names in the locations a template gives of others."""
    if not any(name in text for name in _NAMES_FILES):
        return set()
    try:
        document, _ = parse_template(text)
    except TemplateError:
        return set()  # the parser says what is wrong with it
    found: set[str] = set()
    pending: list[Any] = [document]
    while pending:
        node = pending.pop()
        if isinstance(node, Mapping):
            for name in _NAMES_FILES:
                for location in _texts(node.get(name), document):
                    found.update(_FILE_NAME.findall(location))
            pending.extend(node.values())
        elif isinstance(node, list):
            pending.extend(node)
    return found


def _texts(node: Any, document: Mapping[str, Any], depth: int = 0) -> list[str]:  # noqa: ANN401
    """Return the texts a location may be, read without evaluating the template.

    Every branch of ``Fn::If`` and entry of a map counts, because a template that is nested
    only in another environment is no stack of its own either.
    """
    if isinstance(node, str):
        return [node]
    if depth > _MAX_NESTING:
        return []
    if isinstance(node, Mapping) and len(node) == 1:
        [(name, argument)] = node.items()
        parts = argument if isinstance(argument, list) else [argument]
        if name == "Ref":
            return [_default(argument, document)]
        if name == "Fn::Sub" and parts and isinstance(parts[0], str):
            own = parts[1] if len(parts) > 1 and isinstance(parts[1], Mapping) else {}
            given = {str(k): _first(v, document, depth) for k, v in own.items()}
            return [_FILLED.sub(lambda m: given.get(m[1]) or _default(m[1], document), parts[0])]
        if name == "Fn::Join" and len(parts) == 2 and isinstance(parts[1], list):
            return [str(parts[0]).join(_first(p, document, depth) for p in parts[1])]
        if name == "Fn::FindInMap" and parts:
            node = as_mapping(document.get("Mappings")).get(str(parts[0]))
    inner = node.values() if isinstance(node, Mapping) else node if isinstance(node, list) else []
    return [text for part in inner for text in _texts(part, document, depth + 1)]


def _first(node: Any, document: Mapping[str, Any], depth: int) -> str:  # noqa: ANN401
    return next(iter(_texts(node, document, depth + 1)), "")


def _default(name: Any, document: Mapping[str, Any]) -> str:  # noqa: ANN401
    """Return a parameter's default, or nothing."""
    found = as_mapping(as_mapping(document.get("Parameters")).get(str(name))).get("Default")
    return found if isinstance(found, str) else ""


def _match(name: str, template: Path, by_name: dict[str, list[Path]]) -> Path | None:
    """Return the template a path or URL names, by its longest ending that fits one file."""
    beside = Path(os.path.normpath(template.parent / name))
    if beside in by_name.get(beside.name, []):
        return beside
    parts = [p for p in name.split("/") if p not in ("", ".", "..")]
    fits = by_name.get(parts[-1], []) if parts else []
    for start in range(len(parts)):
        ending = tuple(parts[start:])
        matching = [f for f in fits if f.parts[-len(ending) :] == ending]
        if len(matching) > 1:
            below = [f for f in matching if f.is_relative_to(template.parent)]
            return below[0] if len(below) == 1 else None
        if matching:
            return matching[0]
    return None
