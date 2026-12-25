"""Find CDK apps and CloudFormation templates.

A CDK app is a directory with a ``cdk.json``, or a cloud assembly (``cdk.out``) on its own.
Every file of its assembly belongs to it. Any other file that is a template is a root,
unless another template nests or includes it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from stackweight.ingest.finders import Tree

__all__ = ["cdk_roots", "is_template", "template_roots"]

TEMPLATE_SUFFIXES: Final = (".yaml", ".yml", ".json", ".template")
_NOT_SOURCE: Final = frozenset({"node_modules", "site-packages", ".venv", "venv"})
_BUILD: Final = ".aws-sam"
_VERSION: Final = "AWSTemplateFormatVersion"
_AWS_TYPE: Final = re.compile(r"""["']?Type["']?\s*:\s*["']?(?:AWS|Alexa|Custom)::""")
_YAML_HEAD: Final = re.compile(r"^[\"']?(AWSTemplateFormatVersion|Resources)[\"']?\s*:", re.M)
_NESTED: Final = re.compile(
    r"""["']?(?:TemplateURL|Location)["']?\s*:(.{0,600}?)(?=\n\s*["']?(?:Parameters|Type|Tags|"""
    r"""Properties|TimeoutInMinutes|NotificationARNs)["']?\s*:|\Z|\n\s*\n)""",
    re.DOTALL,
)
_FILE_NAME: Final = re.compile(r"([A-Za-z0-9_./-]*[A-Za-z0-9_-]+\.(?:ya?ml|json|template))\b")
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
    if text.lstrip()[:1] != "{":
        heads = {m[1] for m in _YAML_HEAD.finditer(text)}
        return _VERSION in heads or ("Resources" in heads and bool(_AWS_TYPE.search(text)))
    if _VERSION not in text and not _AWS_TYPE.search(text):
        return False
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        # Broken JSON still counts, so that the parser can say what is wrong with it.
        return _VERSION in text or _YAML_HEAD.search(text) is not None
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
        if "TemplateURL" not in text and "Location" not in text:
            continue
        for block in _NESTED.finditer(text):
            for name in _FILE_NAME.findall(block[1]):
                target = _match(name, path, by_name)
                if target is not None and target != path:
                    nested.add(target)
    return nested


def _match(name: str, template: Path, by_name: dict[str, list[Path]]) -> Path | None:
    """Return the template a path or URL names, by its longest ending that fits one file."""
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
