"""Build one kustomization and everything it uses.

The order is ``kustomize build``'s own: resources, then generators, then components, then the
kustomization's changes (patches, namespace, prefix and suffix, labels, annotations, JSON
patches, replicas, images, replacements)
(https://kubectl.docs.kubernetes.io/references/kustomize/kustomization/). What is different:

- nothing is fetched. A base at a web address is reported and left out;
- generated ConfigMaps and Secrets keep their plain name without the hash that ``kustomize``
  appends, so an address stays the same when a setting changes. A Secret's values are not read;
- a part that is wrong is reported and skipped, and the rest is still built.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Final

from stackweight.ingest.kubernetes import KUSTOMIZATION_NAMES, charts_of
from stackweight.ingest.tree import Tree
from stackweight.models.values import Origin
from stackweight.parsers.kubernetes.documents import read_documents
from stackweight.parsers.kubernetes.helm import ChartValues, render_chart
from stackweight.parsers.kubernetes.kustomize.data import PatchError, child
from stackweight.parsers.kubernetes.kustomize.entries import Entry, Selector
from stackweight.parsers.kubernetes.kustomize.jsonpatch import apply_json_patch
from stackweight.parsers.kubernetes.kustomize.merge import DELETED, merge_patch
from stackweight.parsers.kubernetes.kustomize.replace import (
    apply_replacements,
    apply_vars,
    read_vars,
)
from stackweight.parsers.kubernetes.kustomize.transform import (
    add_annotations,
    add_labels,
    change_images,
    change_namespace,
    change_replicas,
    fix_references,
    rename,
)
from stackweight.parsers.kubernetes.objects import MAX_OBJECTS, ObjectSet, objects_in

__all__ = ["build_overlay"]

_MAX_DEPTH: Final = 40
_MAX_BUILDS: Final = 5_000
_REMOTE: Final = ("http://", "https://", "git@", "ssh://", "git::", "oci://", "file://")
_HOSTS: Final = ("github.com/", "gitlab.com/", "bitbucket.org/")
_LOCAL: Final = "config.kubernetes.io/local-config"
_FIELDS: Final = {
    name.lower(): name
    for name in (
        *("namePrefix", "nameSuffix", "namespace", "commonLabels", "commonAnnotations"),
        *("patchesStrategicMerge", "patchesJson6902", "configMapGenerator", "secretGenerator"),
        *("generatorOptions", "resources", "bases", "components", "patches", "images"),
        *("replicas", "labels", "vars", "replacements"),
    )
}
_PLUGINS: Final = ("transformers", "generators", "validators")


def _listed(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def _is_remote(name: str) -> bool:
    return name.startswith((*_REMOTE, *_HOSTS)) or "?ref=" in name


class _Overlay:
    """Builds one root; files are read once however often they are used."""

    def __init__(self, tree: Tree) -> None:
        self.tree = tree
        self.out = ObjectSet()
        self.read: dict[Path, list[Entry]] = {}
        self.builds = 0
        self.vars: list[tuple[object, list[Entry], Path, int]] = []

    def warn(self, message: str, file: Path, line: int | None = None) -> None:
        self.out.warn("kustomize", message, file.as_posix(), line)

    def lose(self, message: str, file: Path, line: int | None = None) -> None:
        """Warn about something that is in no figure now."""
        self.out.warn("kustomize_left_out", message, file.as_posix(), line)

    # Files

    def text(self, path: Path) -> str | None:
        found = self.tree.text(path)
        if found is not None:
            self.out.files.add(path.as_posix())
        return found

    def _path(self, base: Path, name: str) -> Path | None:
        path = Path(os.path.normpath(base / name))
        return None if path.is_absolute() or ".." in path.parts else path

    def kustomization(self, directory: Path) -> tuple[Path, dict[str, Any], int] | None:
        for name in KUSTOMIZATION_NAMES:
            path = directory / name
            text = self.text(path)
            if text is None:
                continue
            for document in read_documents(text):
                if document.problem is not None:
                    self.warn(document.problem, path, document.line)
                elif isinstance(document.data, dict):
                    # Field names are read without regard to case, as kustomize does.
                    data = {
                        _FIELDS.get(str(k).lower(), str(k)): v for k, v in document.data.items()
                    }
                    return path, data, document.line
            return path, {}, 1
        return None

    def entries(self, path: Path) -> list[Entry] | None:
        """Return fresh entries of a manifest file; ``None`` when it cannot be read."""
        if path not in self.read:
            text = self.text(path)
            if text is None:
                return None
            found = objects_in(text, path.as_posix())
            self.out.warnings += found.warnings
            self.read[path] = [Entry.of(item) for item in found.objects]
        return [entry.copy() for entry in self.read[path]]

    # Building

    def build(self, directory: Path, chain: tuple[Path, ...], under: list[Entry]) -> list[Entry]:
        """Build ``directory`` on top of ``under``, which a component changes too."""
        found = self.kustomization(directory)
        if found is None:
            return under
        file, data, line = found
        self.builds += 1
        if len(chain) > _MAX_DEPTH or self.builds > _MAX_BUILDS:
            self.lose("the bases are nested too deeply; the rest is left out", file, line)
            return under
        entries = under
        for name in [*_listed(data.get("resources")), *_listed(data.get("bases"))]:
            entries += self._resource(name, directory, (*chain, directory), file, line)
            if len(entries) > MAX_OBJECTS:
                self.lose(f"more than {MAX_OBJECTS} objects; the rest is left out", file, line)
                del entries[MAX_OBJECTS:]
                break
        entries += self._charts(data, directory, file, line)
        self._generate(entries, data, directory, file, line)
        for name in _listed(data.get("components")):
            path = self._local(name, directory, file, line, "component")
            if path is None:
                continue
            if path in (*chain, directory):
                self.lose(f"component {name} uses itself; left out", file, line)
            else:
                entries = self.build(path, (*chain, directory), entries)
        self._change(entries, data, directory, file, line)
        for key in _PLUGINS:
            if data.get(key):
                self.warn(f"{key} are plugins and are not run; the objects may differ", file, line)
        return entries

    def _local(
        self, name: object, directory: Path, file: Path, line: int, what: str
    ) -> Path | None:
        if not isinstance(name, str):
            self.lose(f"a {what} is not a path; left out", file, line)
            return None
        if _is_remote(name):
            self.lose(
                f"{what} {name} is not in the stack and is not fetched; what it adds is not "
                "counted. Copy it into the stack to include it",
                file,
                line,
            )
            return None
        path = self._path(directory, name)
        if path is None:
            self.lose(f"{what} {name} is outside the stack; left out", file, line)
        return path

    def _resource(
        self, name: object, directory: Path, chain: tuple[Path, ...], file: Path, line: int
    ) -> list[Entry]:
        if isinstance(name, str) and "\n" in name:
            found = objects_in(name, file.as_posix(), lines=False)
            self.out.warnings += found.warnings
            return [Entry.of(item) for item in found.objects]
        path = self._local(name, directory, file, line, "resource")
        if path is None:
            return []
        if path in chain:
            self.lose(f"{name} uses itself; left out", file, line)
            return []
        entries = self.entries(path) if path.suffix else None
        if entries is not None:
            return entries
        if any(self.tree.text(path / n) is not None for n in KUSTOMIZATION_NAMES):
            return self.build(path, chain, [])
        self.lose(f"{name} is not a manifest or a kustomization; left out", file, line)
        return []

    def _charts(self, data: dict[str, Any], directory: Path, file: Path, line: int) -> list[Entry]:
        """Render the charts a kustomization asks for, when they are in the stack."""
        out: list[Entry] = []
        for place, item in charts_of(data):
            path = self._path(directory, place)
            if path is None or self.tree.text(path / "Chart.yaml") is None:
                source = f" from {item['repo']}" if item.get("repo") else ""
                self.lose(
                    f"the chart {item['name']}{source} is not in {place}, so what it runs is not "
                    "counted; pull it there to include it",
                    file,
                    line,
                )
                continue
            named = [item.get("valuesFile"), *_listed(item.get("additionalValuesFiles"))]
            files = [self._path(directory, n) for n in named if isinstance(n, str)]
            inline = item.get("valuesInline")
            release, space = item.get("releaseName"), item.get("namespace")
            made = render_chart(
                self.tree,
                path,
                ChartValues(
                    files=[
                        self.tree.base / f
                        for f in files
                        if f is not None and self.text(f) is not None
                    ],
                    inline=inline if isinstance(inline, dict) else {},
                    release=release if isinstance(release, str) else None,
                    namespace=space if isinstance(space, str) else None,
                ),
            )
            self.out.warnings += made.warnings
            self.out.files |= made.files
            out += [Entry.of(o) for o in made.objects]
        return out

    # Generators

    def _generate(
        self, entries: list[Entry], data: dict[str, Any], directory: Path, file: Path, line: int
    ) -> None:
        common = data.get("generatorOptions")
        for key, kind in (("configMapGenerator", "ConfigMap"), ("secretGenerator", "Secret")):
            for rule in _listed(data.get(key)):
                if not isinstance(rule, dict) or not isinstance(rule.get("name"), str):
                    self.warn(f"an entry of {key} has no name; left out", file, line)
                    continue
                values = self._values(rule, directory, file, line, secret=kind == "Secret")
                self._generated(entries, kind, rule, values, common, Origin(file=file.as_posix()))

    def _values(
        self, rule: dict[str, Any], directory: Path, file: Path, line: int, *, secret: bool
    ) -> dict[str, str]:
        """Return the keys a generator makes; of a Secret only the keys are kept."""
        out: dict[str, str] = {}
        for pair in _listed(rule.get("literals")):
            name, _, value = str(pair).partition("=")
            quoted = len(value) > 1 and value[0] == value[-1] and value[0] in "\"'"
            out[name] = value[1:-1] if quoted else value
        for given in _listed(rule.get("files")):
            name, has_name, path_text = str(given).rpartition("=")
            path = self._path(directory, path_text)
            text = self.tree.text(path) if path is not None else None
            key = name if has_name else Path(path_text).name
            if text is None and not secret:
                self.warn(f"file {path_text} of {rule['name']} cannot be read", file, line)
            out[key] = text or ""
        envs = [*_listed(rule.get("envs")), rule.get("env")]
        for given in envs:
            path = self._path(directory, given) if isinstance(given, str) else None
            text = self.tree.text(path) if path is not None else None
            for row in (text or "").splitlines():
                if row.strip() and not row.lstrip().startswith("#"):
                    name, _, value = row.strip().partition("=")
                    out[name] = value
        return dict.fromkeys(out, "") if secret else out

    @staticmethod
    def _generated(
        entries: list[Entry],
        kind: str,
        rule: dict[str, Any],
        values: dict[str, str],
        common: object,
        origin: Origin,
    ) -> None:
        behaviour, name, space = rule.get("behavior"), rule["name"], rule.get("namespace")
        if behaviour in ("merge", "replace"):
            target = {"kind": kind, "name": name, "namespace": space}
            for entry in Selector(target, exact=True).of(entries):
                if behaviour == "replace":
                    entry.data["data"] = {}
                child(entry.data, "data").update(values)
                _marked(entry.metadata, common, rule.get("options"))
            return
        metadata: dict[str, Any] = {"name": name}
        if isinstance(space, str):
            metadata["namespace"] = space
        _marked(metadata, common, rule.get("options"))
        made = {"apiVersion": "v1", "kind": kind, "metadata": metadata, "data": values}
        entries.append(Entry(made, origin))

    # Changes

    def _change(
        self, entries: list[Entry], data: dict[str, Any], directory: Path, file: Path, line: int
    ) -> None:
        before = [(e.namespace, e.name) for e in entries]
        for patch in _listed(data.get("patchesStrategicMerge")):
            inline = isinstance(patch, str) and "\n" in patch
            rule = {"patch": patch} if inline else {"path": patch}
            self._patch(entries, rule, directory, file, line)
        for patch in _listed(data.get("patches")):
            rule = {"path": patch} if isinstance(patch, str) else patch
            self._patch(entries, rule, directory, file, line)
        change_namespace(entries, data.get("namespace"))
        rename(entries, data.get("namePrefix"), data.get("nameSuffix"))
        if [(e.namespace, e.name) for e in entries] != before:
            fix_references(entries)
        add_labels(entries, data.get("commonLabels"))
        for rule in _listed(data.get("labels")):
            if isinstance(rule, dict):
                add_labels(
                    entries,
                    rule.get("pairs"),
                    selectors=rule.get("includeSelectors") is True,
                    templates=rule.get("includeTemplates") is True,
                )
        add_annotations(entries, data.get("commonAnnotations"))
        for patch in _listed(data.get("patchesJson6902")):
            self._patch(entries, patch, directory, file, line)
        for name in change_replicas(entries, data.get("replicas")):
            self.warn(f"replicas names {name}, which nothing here is called", file, line)
        change_images(entries, data.get("images"))
        for rule in _listed(data.get("replacements")):
            self._replacement(entries, rule, directory, file, line)
        if data.get("vars"):
            self.vars.append((data["vars"], list(entries), file, line))

    def fill_vars(self, entries: list[Entry]) -> None:
        """Fill in variables once every name is final, as ``kustomize`` does."""
        values: dict[str, object] = {}
        for rules, among, file, line in self.vars:

            def warn(message: str, file: Path = file, line: int = line) -> None:
                self.warn(message, file, line)

            values |= read_vars(among, rules, warn)
        apply_vars(entries, values)

    def _replacement(
        self, entries: list[Entry], rule: object, directory: Path, file: Path, line: int
    ) -> None:
        rules: list[Any] = [rule]
        where, at = file, line
        if isinstance(rule, dict) and isinstance(rule.get("path"), str):
            path = self._path(directory, rule["path"])
            text = self.text(path) if path is not None else None
            if path is None or text is None:
                self.warn(f"replacement file {rule['path']} cannot be read", file, line)
                return
            documents = read_documents(text)
            for document in documents:
                if document.problem is not None:
                    self.lose(f"replacements not made: {document.problem}", path, document.line)
            data = [d.data for d in documents if d.problem is None]
            rules = [r for d in data for r in (d if isinstance(d, list) else [d])]
            where, at = path, 1
        apply_replacements(entries, rules, lambda m: self.warn(m, where, at))

    def _patch(
        self, entries: list[Entry], rule: object, directory: Path, file: Path, line: int
    ) -> None:
        if not isinstance(rule, dict):
            self.warn("a patch is neither a path nor a mapping; not applied", file, line)
            return
        where, text = file, rule.get("patch")
        at = line
        if not isinstance(text, str) and isinstance(rule.get("path"), str):
            path = self._local(rule["path"], directory, file, line, "patch")
            if path is None:
                return
            text = self.text(path)
            if text is None:
                self.warn(f"patch {rule['path']} cannot be read; not applied", file, line)
                return
            where, at = path, 0
        if not isinstance(text, str):
            self.warn("a patch says nothing; not applied", file, line)
            return
        target = rule.get("target") if isinstance(rule.get("target"), dict) else None
        given = rule.get("options")
        options = given if isinstance(given, dict) else {}
        for document in read_documents(text):
            here = at if at else document.line
            if document.problem is not None:
                self.warn(f"a patch was not read: {document.problem}", where, here)
            elif document.data is not None:
                self._apply(entries, document.data, target, options, where, here)

    def _apply(
        self,
        entries: list[Entry],
        patch: object,
        target: dict[str, Any] | None,
        options: dict[str, Any],
        where: Path,
        line: int,
    ) -> None:
        if isinstance(patch, dict) and target is None:
            made = Entry(patch, Origin(file=where.as_posix()))
            if not made.kind or not made.name:
                self.warn("a patch names no kind and name; not applied", where, line)
                return
            space = made.metadata.get("namespace")
            target = {"group": made.group, "kind": made.kind, "name": made.name}
            chosen = Selector(target | {"namespace": space}, exact=True).of(entries)
        elif isinstance(patch, dict | list) and target is not None:
            chosen = Selector(target).of(entries)
        else:
            self.warn("a JSON patch has no target; not applied", where, line)
            return
        if not chosen:
            wanted = " ".join(str(target[k]) for k in ("kind", "name") if target.get(k))
            self.warn(f"a patch fits nothing here: {wanted or 'its target'}", where, line)
        gone: list[Entry] = []
        for entry in chosen:
            before = (entry.kind, entry.name)
            if isinstance(patch, list):
                try:
                    apply_json_patch(entry.data, patch)
                except PatchError as exc:
                    message = f"a patch of {entry.kind} {entry.name} was not applied: {exc}"
                    self.warn(message, where, line)
            elif merge_patch(entry.data, _without_name(patch), entry.group) is DELETED:
                gone.append(entry)
            _named_again(entry, patch, options, before)
        if gone:
            entries[:] = [e for e in entries if not any(e is g for g in gone)]


def _marked(metadata: dict[str, Any], *settings: object) -> None:
    """Add the labels and annotations that generator options ask for."""
    for options in settings:
        for key in ("labels", "annotations"):
            if isinstance(options, dict) and isinstance(options.get(key), dict):
                child(metadata, key).update(options[key])


def _named_again(
    entry: Entry, patch: object, options: dict[str, Any], before: tuple[str, str]
) -> None:
    """Change an object's kind or name, which a patch does only when its options allow it."""
    _kind, name = before
    if isinstance(patch, dict):
        if options.get("allowKindChange") is True and isinstance(patch.get("kind"), str):
            entry.data["kind"] = patch["kind"]
        metadata = patch.get("metadata")
        new = metadata.get("name") if isinstance(metadata, dict) else None
        if options.get("allowNameChange") is True and isinstance(new, str):
            entry.metadata["name"] = new
    if entry.name != name:
        entry.past.append((entry.namespace, name))


def _without_name(patch: dict[str, Any]) -> dict[str, Any]:
    """Return a patch without the fields that only say which object it is for."""
    metadata = patch.get("metadata")
    rest = {k: v for k, v in patch.items() if k not in ("apiVersion", "kind", "metadata")}
    if isinstance(metadata, dict):
        kept = {k: v for k, v in metadata.items() if k not in ("name", "namespace")}
        if kept:
            rest["metadata"] = kept
    return rest


def _finished(entries: Iterable[Entry], out: ObjectSet) -> None:
    for entry in entries:
        notes = entry.metadata.get("annotations")
        if isinstance(notes, dict) and str(notes.get(_LOCAL)).lower() == "true":
            continue  # input for the build itself, never applied
        made = entry.item()
        if isinstance(made, str):
            out.warn("kustomize", f"an object was lost: {made}", entry.origin.file)
        else:
            out.objects.append(made)


def build_overlay(tree: Tree, directory: Path) -> ObjectSet:
    """Return the objects of the kustomization in ``directory``.

    Args:
        tree: The stack's files.
        directory: The overlay, relative to the stack.
    """
    overlay = _Overlay(tree)
    entries = overlay.build(directory, (), [])
    overlay.fill_vars(entries)
    _finished(entries, overlay.out)
    return overlay.out
