"""Find Kubernetes in a stack: Helm charts, Kustomize overlays and plain manifests.

Every YAML and JSON file is a candidate, so the first check is cheap: a manifest has
``apiVersion`` and ``kind`` at the start of a line. Then:

- a directory with ``Chart.yaml`` is a Helm root and owns every file under it. Charts inside
  another chart are its parts, and library charts deploy nothing;
- a directory with a kustomization is a root unless another kustomization uses it, so each
  overlay is a root and the base they share is not. The files it names belong to it;
- the other manifests form one root, named after the directory that holds them all. When
  that would declare the same object twice (``dev/web.yaml`` and ``prod/web.yaml``), each
  directory below it is a root of its own instead.

Templates for Ansible or other tools, and configuration files that only look like objects
(kind, Skaffold, kustomize), are left alone.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from stackweight.ingest.tree import Tree
from stackweight.parsers.kubernetes.documents import read_documents
from stackweight.parsers.kubernetes.objects import objects_in

__all__ = [
    "KUSTOMIZATION_NAMES",
    "Discovery",
    "charts_of",
    "discover",
    "find_kubernetes",
    "first_document",
    "local_paths",
    "looks_like_kubernetes",
]

KUSTOMIZATION_NAMES: Final = ("kustomization.yaml", "kustomization.yml", "Kustomization")
_CHART: Final = "Chart.yaml"
_SUFFIXES: Final = (".yaml", ".yml", ".json")
_API: Final = re.compile(
    r"^\ufeff?[\"']?apiVersion[\"']?[ \t]*:[ \t]*[\"']?([^\s\"'#]+)", re.MULTILINE
)
_KIND: Final = re.compile(
    r"^\ufeff?[\"']?kind[\"']?[ \t]*:[ \t]*[\"']?([A-Za-z][A-Za-z0-9]*)", re.MULTILINE
)
_JSON_API: Final = re.compile(
    r"\bapiVersion[\"']?\s*:\s*[\"']?((?:[^\"'\s/]{1,190}/)?v[0-9][a-z0-9]{0,12})\b"
)
"""In JSON a date such as ``2024-05-01`` is a version of Azure's, not of Kubernetes."""
_JSON_KIND: Final = re.compile(r"\bkind[\"']?\s*:\s*[\"']?[A-Za-z]")
_FLOW: Final = re.compile(r"\ufeff?(?:\s++|#[^\n]*+|---(?=\s)|\.\.\.(?=\s))*+[{\[]")
"""A file whose first document is JSON, after comments and separators."""
_LISTS: Final = re.compile(r"^kind:[ \t]*[\"']?\w*List\b", re.MULTILINE)
_SPLIT: Final = re.compile(r"^---.*$", re.MULTILINE)
_TEMPLATED: Final = re.compile(r"\{\{|\{%")
_TOOL_GROUPS: Final = (
    "kustomize.config.k8s.io/",
    "skaffold/",
    "kind.x-k8s.io/",
    "k3d.io/",
    "eksctl.io/",
    "ctlptl.dev/",
    "kubelet.config.k8s.io/",
    "kubeproxy.config.k8s.io/",
    "kubescheduler.config.k8s.io/",
    "audit.k8s.io/",
    "apiserver.config.k8s.io/",
    "client.authentication.k8s.io/",
    "node.eks.aws/",
    "config.",
    "helm.sh/",
    "getporter.org/",
    "backstage.io/",
    "tilt.dev/",
    "devfile.io/",
    "scaffolder.backstage.io/",
)
"""API versions that belong to a tool's own configuration file, not to a cluster."""


@dataclass(slots=True)
class Discovery:
    """Where each form of Kubernetes is, relative to the stack.

    Attributes:
        helm: Directories of the charts to render.
        kustomize: Directories of the overlays to build.
        plain: The manifest files of each plain root.
        skipped: Manifests beside a kustomization that nothing uses.
    """

    helm: list[Path] = field(default_factory=list)
    kustomize: list[Path] = field(default_factory=list)
    plain: dict[Path, list[Path]] = field(default_factory=dict)
    skipped: list[Path] = field(default_factory=list)

    def roots(self) -> list[Path]:
        """Every root, once, sorted."""
        return sorted({*self.helm, *self.kustomize, *self.plain}, key=Path.as_posix)


def looks_like_kubernetes(text: str, *, is_json: bool = False) -> bool:
    """Whether a file may hold objects for a cluster, without parsing it."""
    versions, kinds = _API.findall(text), _KIND.search(text)
    if is_json or (not versions and _FLOW.match(text)):
        versions, kinds = _JSON_API.findall(text), _JSON_KIND.search(text)
    return kinds is not None and any(not v.startswith(_TOOL_GROUPS) for v in versions)


def local_paths(data: object, *keys: str) -> list[str]:
    """Return the file and directory names a kustomization lists under ``keys``."""
    out: list[str] = []
    if not isinstance(data, dict):
        return out
    for key in keys:
        listed = data.get(key)
        for item in listed if isinstance(listed, list) else []:
            if isinstance(item, dict):
                item = item.get("path")
            if isinstance(item, str) and "\n" not in item:
                out.append(item)
    return out


def _inside(base: Path, name: str) -> Path | None:
    """Return ``base/name`` normalised, or ``None`` when it leaves the stack."""
    path = Path(os.path.normpath(base / name))
    return None if path.is_absolute() or ".." in path.parts else path


def _under(path: Path, dirs: set[Path]) -> bool:
    return path in dirs or any(parent in dirs for parent in path.parents)


def first_document(text: str | None) -> object:
    """Return the data of a file's first document, ``None`` when it has none."""
    documents = read_documents(text) if text is not None else []
    return documents[0].data if documents else None


def _charts(tree: Tree, files: list[Path]) -> tuple[list[Path], set[Path]]:
    dirs = {f.parent for f in files if f.name == _CHART}
    roots: list[Path] = []
    for directory in sorted(dirs, key=lambda d: len(d.parts)):
        if any(parent in dirs for parent in directory.parents):
            continue
        text = tree.text(directory / _CHART)
        chart = first_document(text)
        if text is not None and not isinstance(chart, dict) and _has_templates(files, directory):
            roots.append(directory)  # the parser says what is wrong with Chart.yaml
        elif isinstance(chart, dict) and chart.get("name") and chart.get("type") != "library":
            roots.append(directory)
    return roots, dirs


def _has_templates(files: list[Path], directory: Path) -> bool:
    return any(directory / "templates" in f.parents for f in files)


def charts_of(data: object) -> list[tuple[str, dict[str, Any]]]:
    """Return the charts a kustomization renders: the directory each is in, and its entry."""
    if not isinstance(data, dict):
        return []
    settings = data.get("helmGlobals")
    home = settings.get("chartHome") if isinstance(settings, dict) else None
    home = home if isinstance(home, str) and home else "charts"
    charts = data.get("helmCharts")
    out = []
    for item in charts if isinstance(charts, list) else []:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            out.append((f"{home}/{item['name']}", item))
    return out


def _kustomizations(
    tree: Tree, files: list[Path]
) -> tuple[list[Path], set[Path], set[Path], set[Path]]:
    """Return the overlay roots, the files and charts they use, and every kustomization's dir."""
    found = {f.parent: f for f in files if f.name in KUSTOMIZATION_NAMES}
    used: dict[Path, set[Path]] = {}
    owned: set[Path] = set()
    components: set[Path] = set()
    charts: set[Path] = set()
    for directory, file in found.items():
        data = first_document(tree.text(file))
        if isinstance(data, dict) and data.get("kind") == "Component":
            components.add(directory)
        charts |= {p for n, _ in charts_of(data) if (p := _inside(directory, n)) is not None}
        names = local_paths(data, "resources", "bases", "components")
        targets = {p for n in names if (p := _inside(directory, n)) is not None}
        used[directory] = {t for t in targets if t in found and t != directory}
        others = local_paths(
            data,
            *("patches", "patchesStrategicMerge", "patchesJson6902", "crds", "configurations"),
            *("replacements", "transformers", "generators", "validators", "openapi"),
        )
        owned |= {t for t in targets if t not in found}
        owned |= {p for n in others if (p := _inside(directory, n)) is not None}
    called = {target for targets in used.values() for target in targets}
    roots = {d for d in found if d not in called and d not in components}
    reached, pending = set(roots), list(roots)
    while pending:
        for target in used[pending.pop()] - reached:
            reached.add(target)
            pending.append(target)
    # Overlays reached from no root only use each other in a cycle; keep them visible.
    lost = found.keys() - reached - components
    return sorted(roots | lost, key=Path.as_posix), owned, charts, set(found)


def _identities(text: str) -> Iterator[tuple[str, str, str]]:
    """Yield the kind, namespace and name of each object, read without parsing where possible."""
    if _FLOW.match(text) or _LISTS.search(text):
        for item in objects_in(text, "").objects:
            yield item.kind, str(item.metadata.get("namespace") or ""), item.name
        return
    for part in _SPLIT.split(text):
        kind = _KIND.search(part)
        if kind is None:
            continue
        name = space = ""
        inside, indent = False, 0
        for line in part.splitlines():
            if line.startswith("metadata:"):
                inside, indent = True, 0
                continue
            if not inside or not line.strip():
                continue
            depth = len(line) - len(line.lstrip())
            if depth == 0:
                break
            indent = indent or depth
            key, _, value = line.strip().partition(":")
            if depth == indent and key == "name":
                name = value.split("#")[0].strip(" \"'")
            elif depth == indent and key == "namespace":
                space = value.split("#")[0].strip(" \"'")
        if name:
            yield kind[1], space, name


def _split(
    top: Path, files: list[Path], names: dict[Path, set[tuple[str, str, str]]]
) -> Iterator[tuple[Path, list[Path]]]:
    """Yield the plain roots below ``top``: one, or one per directory when objects repeat."""
    groups: dict[Path, list[Path]] = {}
    for file in files:
        rest = file.relative_to(top).parts
        groups.setdefault(top / rest[0] if len(rest) > 1 else top, []).append(file)
    seen: set[tuple[str, str, str]] = set()
    repeated = False
    for group in groups.values():
        mine = set().union(*(names[f] for f in group))
        repeated = repeated or bool(mine & seen)
        seen |= mine
    only = min(groups) if len(groups) == 1 else top
    if only != top:
        yield from _split(only, groups[only], names)
    elif not repeated:
        yield top, files
    else:
        for directory, group in sorted(groups.items()):
            if directory == top:
                yield top, group
            else:
                yield from _split(directory, group, names)


def _common(files: Iterable[Path]) -> Path:
    parents = [f.parent.as_posix() for f in files]
    return Path(os.path.commonpath(parents)) if "." not in parents else Path()


def discover(tree: Tree) -> Discovery:
    """Find every Kubernetes root among the unclaimed files of ``tree``."""
    files = [*tree.files(*_SUFFIXES, "Kustomization")]
    charts, chart_dirs = _charts(tree, files)
    files = [f for f in files if not _under(f.parent, chart_dirs)] if chart_dirs else files
    overlays, owned, used, kustomize_dirs = _kustomizations(tree, files)
    found = Discovery(helm=[c for c in charts if c not in used], kustomize=overlays)
    plain: list[Path] = []
    names: dict[Path, set[tuple[str, str, str]]] = {}
    for file in files:
        if file in owned or file.name in KUSTOMIZATION_NAMES or _under(file, owned):
            continue
        text = tree.text(file)
        if text is None or not looks_like_kubernetes(text, is_json=file.suffix == ".json"):
            continue
        if "templates" in file.parts and _TEMPLATED.search(text):
            continue
        if file.parent in kustomize_dirs:
            found.skipped.append(file)
            continue
        plain.append(file)
        names[file] = set(_identities(text))
    if plain:
        found.plain = dict(_split(_common(plain), plain, names))
    return found


def find_kubernetes(tree: Tree) -> list[Path]:
    """Return the Kubernetes roots of a stack, and claim nothing: later finders check kinds."""
    return discover(tree).roots()
