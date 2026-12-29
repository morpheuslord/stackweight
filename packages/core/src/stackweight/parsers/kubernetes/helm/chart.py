"""Read a chart's files and values, and render it with the charts it depends on.

This follows what ``helm template`` does
(https://helm.sh/docs/chart_template_guide/getting_started/): values from ``values.yaml``,
then the files and settings a person gives, a subchart's part of them, ``global`` for all of
them, and dependencies switched by conditions and tags. Nothing is downloaded. A dependency
that is not in ``charts/`` is reported, with an object that says its cost is not known.
"""

from __future__ import annotations

import os
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from functools import cache
from pathlib import Path
from typing import Any, Final, cast

from stackweight.hiding.values import hide_named
from stackweight.ingest.tree import Tree
from stackweight.models.parsed_stack import StackWarning
from stackweight.models.values import JSONValue, Origin
from stackweight.parsers.kubernetes.documents import read_documents
from stackweight.parsers.kubernetes.helm.errors import TemplateError
from stackweight.parsers.kubernetes.helm.evaluate import Engine
from stackweight.parsers.kubernetes.helm.functions import FUNCTIONS
from stackweight.parsers.kubernetes.helm.packed import unpacked
from stackweight.parsers.kubernetes.helm.semver import meets
from stackweight.parsers.kubernetes.helm.syntax import Define
from stackweight.parsers.kubernetes.helm.values import Methods, is_empty
from stackweight.parsers.kubernetes.objects import KubeObject, ObjectSet, objects_in

__all__ = ["CHART_KIND", "ChartValues", "render_chart"]

CHART_KIND: Final = "Chart"
"""The kind of the object that stands for a chart that is not in the stack."""

LEFT_OUT: Final = "helm_left_out"
"""Code of a warning about something that is in no figure now."""

_KUBERNETES: Final = "v1.35.0"
"""The version a chart sees, as ``helm template`` shows its own when no cluster is asked."""
_MAX_CHARTS: Final = 200
_MAX_DEPTH: Final = 12
_MAX_NOTES: Final = 12
_MAX_SAME: Final = 3
_API: Final = re.compile(
    r"(?:v1|(?:apps|batch|autoscaling|policy|networking\.k8s\.io|rbac\.authorization\.k8s\.io"
    r"|storage\.k8s\.io|scheduling\.k8s\.io|apiextensions\.k8s\.io|admissionregistration\.k8s\.io"
    r"|coordination\.k8s\.io|discovery\.k8s\.io|events\.k8s\.io|node\.k8s\.io|certificates\.k8s\.io"
    r"|apiregistration\.k8s\.io|authentication\.k8s\.io|authorization\.k8s\.io"
    r"|flowcontrol\.apiserver\.k8s\.io)/v1|autoscaling/v2|flowcontrol\.apiserver\.k8s\.io/v1)"
    r"(?:/[A-Za-z]+)?"
)
_TEMPLATES: Final = (".yaml", ".yml", ".tpl", ".txt", ".json")
_GLUED: Final = re.compile(r"^---(?=[^\s-])", re.MULTILINE)
"""A separator whose line end a template trimmed; Helm splits there all the same."""
_KEPT: Final = {
    "apiVersion": "APIVersion",
    "kubeVersion": "KubeVersion",
    "appVersion": "AppVersion",
}


@dataclass(slots=True)
class ChartValues:
    """What a person gives a chart: values files, later ones winning, and single settings."""

    files: list[Path] = field(default_factory=list)
    settings: dict[str, JSONValue] = field(default_factory=dict)
    inline: dict[str, Any] = field(default_factory=dict)
    release: str | None = None
    namespace: str | None = None


@dataclass(slots=True)
class _Chart:
    """One chart on disk: its description, default values, files and subcharts."""

    path: str
    about: dict[str, Any]
    values: dict[str, Any]
    files: dict[str, str]
    parts: dict[str, _Chart] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return str(self.about.get("name") or Path(self.path).name or "chart")


def _fits(rule: str, path: str) -> bool:
    """Whether a path meets a pattern as Go's ``filepath.Match`` does, part by part."""
    wanted, parts = rule.split("/"), path.split("/")
    return len(wanted) == len(parts) and all(map(fnmatchcase, parts, wanted))


def _without_ignored(files: dict[str, str]) -> dict[str, str]:
    """Leave out what the chart's ``.helmignore`` names, as Helm does when it loads a chart.

    A pattern without a slash is for the last part of a path, one that ends in a slash for
    directories only (https://helm.sh/docs/chart_template_guide/helm_ignore_file/).
    """
    rules = [r for line in files.get(".helmignore", "").splitlines()[:500] if (r := line.strip())]
    rules = [r for r in rules if not r.startswith("#")]
    if not rules:
        return files

    @cache
    def ignored(path: str, *, directory: bool) -> bool:
        for rule in rules:
            negated, pattern = rule.startswith("!"), rule.removeprefix("!")
            wants_directory, pattern = pattern.endswith("/"), pattern.removesuffix("/")
            whole = "/" in pattern
            fits = _fits(pattern.removeprefix("/"), path if whole else path.rpartition("/")[2])
            if negated and ((wants_directory and not directory) or not fits):
                return True
            if not negated and fits and (directory or not wants_directory):
                return True
        return False

    def kept(path: str) -> bool:
        above = path.split("/")[:-1]
        inside = ("/".join(above[: i + 1]) for i in range(len(above)))
        return not ignored(path, directory=False) and not any(
            ignored(parent, directory=True) for parent in inside
        )

    return {path: text for path, text in files.items() if kept(path)}


def _first(text: str | None) -> dict[str, Any]:
    for document in read_documents(text) if text is not None else ():
        if isinstance(document.data, dict):
            return document.data
    return {}


def _merged(
    over: Mapping[str, Any],
    under: Mapping[str, Any],
    depth: int = 0,
    *,
    nulls: bool = False,
    parts: Collection[str] = (),
) -> dict[str, Any]:
    """Return ``over`` completed with ``under``; a null in ``over`` removes the default.

    ``nulls`` keeps the nulls, for values that still have to go over a chart's defaults. Those
    under the names in ``parts`` are always kept: they are for the defaults of a subchart.
    """
    out = dict(under)
    for key, value in over.items():
        if value is None and not nulls:
            out.pop(key, None)
        elif isinstance(value, dict) and depth < 60:
            below = out.get(key)
            keep = nulls or key in parts
            below = below if isinstance(below, dict) else {}
            out[key] = _merged(value, below, depth + 1, nulls=keep)
        else:
            out[key] = value
    return out


def _at(values: Mapping[str, Any], path: str) -> object:
    found: object = values
    for key in path.split("."):
        found = found.get(key) if isinstance(found, dict) else None
    return found


_PART: Final = re.compile(r"((?:\\.|[^.\\\[\]])+)|\[([0-9]{1,4})\]")


def _put(values: dict[str, Any], path: str, value: JSONValue) -> None:
    """Set ``a.b[0].c`` as ``helm --set`` does; dots after a backslash belong to the name."""
    parts: list[str | int] = [
        int(m[2]) if m[2] is not None else re.sub(r"\\(.)", r"\1", m[1])
        for m in _PART.finditer(path)
    ]
    if not parts or not isinstance(parts[0], str):
        return
    holder: Any = values
    for index, part in enumerate(parts):
        last = index == len(parts) - 1
        empty: Any = [] if not last and isinstance(parts[index + 1], int) else {}
        if isinstance(part, int):
            while len(holder) <= part:
                holder.append(None)
        elif part not in holder:
            holder[part] = None
        if last:
            holder[part] = value
        else:
            if not isinstance(holder[part], type(empty)):
                holder[part] = empty
            holder[part] = type(empty)(holder[part])
            holder = holder[part]


@dataclass(slots=True)
class _Page:
    """One template file: the name other templates know it by, its file, text and data."""

    called: str
    file: str
    text: str
    data: dict[str, Any] | None

    @property
    def order(self) -> tuple[int, str]:
        """Helm reads the deepest files first, then by name from the last to the first."""
        return self.called.count("/"), self.called


class _Loader:
    """Reads charts from the stack's files, or from packed charts in ``charts/``."""

    def __init__(self, tree: Tree, out: ObjectSet) -> None:
        self.tree = tree
        self.out = out
        self.count = 0
        self.by_dir: dict[Path, list[Path]] = {}
        for path in tree.every():
            self.by_dir.setdefault(path.parent, []).append(path)

    def files_below(self, directory: Path) -> dict[str, str]:
        """Return the text of every file below ``directory`` by its path from there."""
        out: dict[str, str] = {}
        for parent, files in self.by_dir.items():
            if parent != directory and directory not in parent.parents:
                continue
            for path in files:
                text = self.tree.text(path)
                if text is not None:
                    out[path.relative_to(directory).as_posix()] = text
        return out

    def told(self, text: str | None, name: str) -> None:
        """Say why a file of values cannot be read; Helm would stop there."""
        for document in read_documents(text) if text is not None else ():
            problem = document.problem
            if (
                problem is None
                and document.data is not None
                and not isinstance(document.data, dict)
            ):
                problem = "expected names with values"
            if problem is not None:
                why = f"the values in {name} were not read: {problem}"
                self.out.warn(LEFT_OUT, why, name, document.line)

    def chart(self, name: str, files: dict[str, str], depth: int = 0) -> _Chart | None:
        """Build the chart whose files are given by their path from its directory."""
        self.count += 1
        if self.count > _MAX_CHARTS or depth > _MAX_DEPTH:
            message = "too many charts inside each other; the rest is left out"
            self.out.warn(LEFT_OUT, message, name)
            return None
        files = _without_ignored(files) if depth == 0 else files
        about = _first(files.get("Chart.yaml"))
        if not about:
            self.out.warn(
                LEFT_OUT, "Chart.yaml cannot be read", f"{name}/Chart.yaml".removeprefix("./")
            )
            return None
        if "dependencies" not in about and "requirements.yaml" in files:
            about["dependencies"] = _first(files["requirements.yaml"]).get("dependencies")
        own: dict[str, str] = {}
        parts: dict[str, dict[str, str]] = {}
        for path, text in files.items():
            head, _, rest = path.partition("/")
            if head == "charts" and "/" in rest:
                part, _, inner = rest.partition("/")
                parts.setdefault(part, {})[inner] = text
            elif head != "charts":
                own[path] = text
        self.told(own.get("values.yaml"), f"{name}/values.yaml".removeprefix("./"))
        made = _Chart(name, about, _first(own.get("values.yaml")), own)
        for part, inside in sorted(parts.items()):
            if "Chart.yaml" in inside and not part.startswith(("_", ".")):
                found = self.chart(f"{name}/charts/{part}", inside, depth + 1)
                if found is not None:
                    made.parts[found.name] = found
        for archive in self.tree.packed(Path(name) / "charts") if "!" not in name else ():
            packed = unpacked(self.tree.base / archive)
            if packed is None:
                self.out.warn(LEFT_OUT, "the packed chart cannot be read", archive.as_posix())
                continue
            self.out.files.add(archive.as_posix())
            found = self.chart(f"{archive.as_posix()}!", packed, depth + 1)
            if found is not None:
                made.parts.setdefault(found.name, found)
        return made


class _Render:
    """Renders one chart with its values."""

    def __init__(self, loader: _Loader, out: ObjectSet, given: ChartValues) -> None:
        self.loader = loader
        self.out = out
        self.given = given
        self.engine = Engine(self._note)
        self.release: dict[str, Any] = {}
        self.pages: list[_Page] = []
        self.tags: object = None
        self.notes = 0

    def _warn(self, message: str, name: str, line: int | None, code: str = "helm") -> None:
        plain = name if "!" not in name else name.partition("!")[0]
        if name.startswith("a text given"):
            plain, message = self.where, f"{message}, in a text of the values"
            line = None
        self.out.warn(code, message, plain, line)

    where = ""

    # Values

    def values(self, chart: _Chart) -> dict[str, Any]:
        """Return the chart's values with everything a person gave on top."""
        given: dict[str, Any] = {}
        for path in self.given.files:
            text = self._file(path)
            self.loader.told(text, self._shown(path))
            given = _merged(_first(text), given, nulls=True)
        given = _merged(self.given.inline, given, nulls=True)
        for key, value in self.given.settings.items():
            _put(given, key, value)
        whole = _merged(given, chart.values, parts=self._parts(chart))
        return cast("dict[str, Any]", hide_named(whole))

    def _shown(self, path: Path) -> str:
        base = self.loader.tree.base
        return path.relative_to(base).as_posix() if path.is_relative_to(base) else path.name

    def _file(self, path: Path) -> str | None:
        try:
            if path.stat().st_size > 5_000_000:
                return None
            return path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            self.out.warn("helm_values", f"values file {path.name} cannot be read")
            return None

    # Dependencies

    def _dependencies(self, chart: _Chart) -> list[dict[str, Any]]:
        listed = chart.about.get("dependencies")
        return [d for d in (listed if isinstance(listed, list) else []) if isinstance(d, dict)]

    def _parts(self, chart: _Chart) -> dict[str, _Chart | None]:
        """Return the charts below a chart by the names that values are given under."""
        listed = self._dependencies(chart)
        named = {str(d.get("name")) for d in listed}
        out: dict[str, _Chart | None] = {n: p for n, p in chart.parts.items() if n not in named}
        for dependency in listed:
            out[_called(dependency)] = self._part(chart, dependency)
        return out

    def _part(self, chart: _Chart, dependency: Mapping[str, Any]) -> _Chart | None:
        """Return the chart of a dependency: from ``charts/``, or a directory of the stack."""
        wanted = str(dependency.get("name"))
        if wanted not in chart.parts:
            found = self._local(chart, dependency)
            if found is not None:
                chart.parts[wanted] = found
        return chart.parts.get(wanted)

    def _whole(self, chart: _Chart, values: Mapping[str, Any], depth: int = 0) -> dict[str, Any]:
        """Return values with the defaults of the charts below, which conditions look at too."""
        out = dict(values)
        for name, part in self._parts(chart).items() if depth < _MAX_DEPTH else ():
            mine = values.get(name)
            if part is not None and isinstance(mine, dict | None):
                out[name] = self._whole(part, _merged(mine or {}, part.values), depth + 1)
        return out

    def _enabled(
        self, dependency: Mapping[str, Any], values: Mapping[str, Any], tagged: object
    ) -> bool:
        condition = dependency.get("condition")
        for path in str(condition).split(",") if condition else ():
            found = _at(values, path.strip())
            if isinstance(found, bool):
                return found
        tags, wanted = dependency.get("tags"), tagged
        if isinstance(tags, list) and isinstance(wanted, dict):
            told = [wanted[t] for t in tags if isinstance(wanted.get(t), bool)]
            if told:
                return any(told)
        return True

    def _local(self, chart: _Chart, dependency: Mapping[str, Any]) -> _Chart | None:
        """Return a dependency whose repository is a directory of the stack."""
        place = dependency.get("repository")
        if not isinstance(place, str) or not place.startswith("file://") or "!" in chart.path:
            return None
        path = Path(os.path.normpath(Path(chart.path) / place.removeprefix("file://")))
        if path.is_absolute() or ".." in path.parts:
            return None
        files = self.loader.files_below(path)
        return self.loader.chart(path.as_posix(), files) if "Chart.yaml" in files else None

    def _missing(self, chart: _Chart, dependency: Mapping[str, Any], name: str) -> None:
        place, version = dependency.get("repository"), dependency.get("version")
        what = f"{dependency.get('name')} {version or ''}".strip()
        source = f" from {place}" if isinstance(place, str) and place else ""
        file = f"{chart.path}/Chart.yaml".removeprefix("./")
        self.out.warn(
            "helm_dependency",
            f"the chart {what}{source} is not in charts/, so what it runs is not counted; "
            "add it with helm dependency update",
            file,
        )
        data = {
            "apiVersion": "helm.sh/v2",
            "kind": CHART_KIND,
            "metadata": {"name": name, "namespace": self.release["Namespace"]},
            "chart": dependency.get("name"),
            "version": version,
            "repository": place,
        }
        space = str(self.release["Namespace"])
        origin = Origin(file=file)
        self.out.objects.append(KubeObject("helm.sh", "v2", CHART_KIND, name, space, data, origin))

    # Collecting

    def collect(self, chart: _Chart, values: dict[str, Any], base: str, depth: int = 0) -> Any:  # noqa: ANN401
        """Gather a chart's templates, deepest charts first, and return what they see."""
        subcharts: dict[str, Any] = {}
        named: list[tuple[str, _Chart, bool]] = []
        used: set[str] = set()
        whole = self._whole(chart, values)
        # Only the values of the chart that is installed switch tags, also those further down.
        if depth == 0:
            self.tags = values.get("tags")
        own_tags = chart.values.get("tags")
        tags = _merged(
            self.tags if isinstance(self.tags, dict) else {},
            own_tags if isinstance(own_tags, dict) else {},
        )
        for dependency in self._dependencies(chart):
            name = _called(dependency)
            part = self._part(chart, dependency)
            used.add(str(dependency.get("name")))
            if not self._enabled(dependency, whole, tags):
                continue
            if part is None:
                self._missing(chart, dependency, name)
                continue
            usual = chart.values.get(name)
            theirs = _merged(usual if isinstance(usual, dict) else {}, part.values)
            self._import(dependency, theirs, values)
            named.append((name, part, True))
        named += [(n, p, True) for n, p in chart.parts.items() if n not in used]
        shared = values.get("global")
        for name, part, _ in named if depth < _MAX_DEPTH else ():
            mine = values.get(name)
            given = dict(mine) if isinstance(mine, dict) else {}
            merged = _merged(given, part.values, parts=self._parts(part))
            inner = cast("dict[str, Any]", hide_named(merged))
            if isinstance(shared, dict):
                own = inner.get("global")
                inner["global"] = _merged(shared, own if isinstance(own, dict) else {})
            values[name] = inner
            subcharts[name] = self.collect(part, inner, f"{base}/charts/{name}", depth + 1)
        about = {_KEPT.get(k, k[:1].upper() + k[1:]): v for k, v in chart.about.items()}
        about["Name"] = Path(base).name if depth else chart.name
        context: dict[str, Any] = {
            "Values": values,
            "Chart": about,
            "Release": self.release,
            "Capabilities": _capabilities(),
            "Files": _files(chart.files),
            "Subcharts": subcharts,
        }
        library = chart.about.get("type") == "library"
        for path, text in chart.files.items():
            if not path.startswith("templates/") or not path.endswith(_TEMPLATES):
                continue
            name = f"{chart.path}/{path}".removeprefix("./")
            self.out.files.add(name.partition("!")[0])
            last = path.rpartition("/")[2]
            silent = library or last.startswith("_") or last == "NOTES.txt"
            self.pages.append(_Page(f"{base}/{path}", name, text, None if silent else context))
        return context

    @staticmethod
    def _import(
        dependency: Mapping[str, Any], theirs: Mapping[str, Any], values: dict[str, Any]
    ) -> None:
        """Copy the subchart values that a dependency's ``import-values`` names."""
        for rule in dependency.get("import-values") or []:
            if isinstance(rule, str):
                found, parent = _at(theirs, f"exports.{rule}"), ""
            elif isinstance(rule, dict):
                found, parent = _at(theirs, str(rule.get("child"))), str(rule.get("parent"))
            else:
                continue
            if not isinstance(found, dict):
                continue
            if parent in ("", "."):
                values.update(_merged(values, found))
            else:
                old = _at(values, parent)
                _put(values, parent, _merged(old if isinstance(old, dict) else {}, found))

    def run(self, chart: _Chart) -> None:
        """Render every template and read the objects it writes."""
        name = self.given.release or chart.name
        self.release.update(
            Name=name,
            Namespace=self.given.namespace or "default",
            Service="Helm",
            IsInstall=True,
            IsUpgrade=False,
            Revision=1,
        )
        needed = chart.about.get("kubeVersion")
        self.collect(chart, self.values(chart), chart.name)
        if isinstance(needed, str) and not _supported(needed):
            message = f"the chart is for Kubernetes {needed}; it is read as {_KUBERNETES}"
            self.out.warn("helm", message, f"{chart.path}/Chart.yaml".removeprefix("./"))
        self.pages.sort(key=lambda p: p.order, reverse=True)
        parsed: list[tuple[_Page, Define]] = []
        for page in self.pages:
            try:
                parsed.append((page, self.engine.add(page.file, page.text, page.called)))
            except TemplateError as exc:
                message = f"a template was not read: {exc.message}"
                self._warn(message, exc.name or page.file, exc.line, LEFT_OUT)
        for page, body in parsed:
            if page.data is not None:
                self._page(page, body)
        self._shorten()
        if self.notes > _MAX_NOTES:
            more = self.notes - _MAX_NOTES
            message = f"{more} more values that the chart reads are not set"
            self.out.warn("helm", message, f"{chart.path}/values.yaml".removeprefix("./"))

    def _shorten(self) -> None:
        """Keep the first of many equal warnings; a missing library breaks every template."""
        seen: dict[str, list[StackWarning]] = {}
        for warning in self.out.warnings:
            seen.setdefault(warning.message, []).append(warning)
        kept = {id(w) for same in seen.values() for w in same[:_MAX_SAME]}
        self.out.warnings = [w for w in self.out.warnings if id(w) in kept]
        for message, same in seen.items():
            if len(same) > _MAX_SAME:
                self.out.warn("helm", f"{message} (in {len(same) - _MAX_SAME} more places)")

    def _page(self, page: _Page, body: Define) -> None:
        self.where = page.file.partition("!")[0]
        if page.data is not None:
            # All files of a chart share one mapping, which some charts change on purpose.
            base = f"{page.called.partition('/templates/')[0]}/templates"
            page.data["Template"] = {"Name": page.called, "BasePath": base}
        try:
            text = self.engine.render(page.file, body, page.data)
        except TemplateError as exc:
            message = f"a template was not rendered: {exc.message}"
            self._warn(message, exc.name or page.file, exc.line, LEFT_OUT)
            return
        if not text.strip():
            return
        found = objects_in(_GLUED.sub("---\n", text), self.where, lines=False)
        for item in found.objects:
            if not _is_test(item):
                self._place(item)
        self.out.warnings += found.warnings

    def _note(self, message: str, name: str, line: int) -> None:
        """Report a value that is not set; a chart that misses many gets the first ones."""
        self.notes += 1
        if self.notes <= _MAX_NOTES:
            self._warn(message, name, line)

    def _place(self, item: KubeObject) -> None:
        """Add an object; one without a namespace goes to the release's."""
        space = self.release["Namespace"]
        if item.namespace == "default" and "namespace" not in item.metadata and space != "default":
            data = {**item.data, "metadata": {**item.metadata, "namespace": space}}
            item = item.with_data(data) or item
        self.out.objects.append(item)


def _called(dependency: Mapping[str, Any]) -> str:
    """Return the name a dependency's values are given under."""
    return str(dependency.get("alias") or dependency.get("name"))


def _supported(wanted: str) -> bool:
    try:
        return meets(wanted, _KUBERNETES)
    except TemplateError:
        return True


def _is_test(item: KubeObject) -> bool:
    notes = item.metadata.get("annotations")
    hook = str(notes.get("helm.sh/hook", "")) if isinstance(notes, dict) else ""
    return "test" in hook


def _capabilities() -> Methods:
    major, minor = _KUBERNETES[1:].split(".")[:2]
    version = Methods(
        {},
        {
            "Version": _KUBERNETES,
            "GitVersion": _KUBERNETES,
            "Major": major,
            "Minor": minor,
        },
        text=_KUBERNETES,
    )
    versions = Methods({"Has": lambda name: _API.fullmatch(str(name)) is not None})
    helm = Methods({}, {"Version": "v4.0.0", "GitCommit": "", "GoVersion": ""}, text="v4.0.0")
    return Methods(
        {}, {"KubeVersion": version, "APIVersions": versions, "HelmVersion": helm}, text=""
    )


def _files(files: Mapping[str, str]) -> Methods:
    """Return ``.Files``: the chart's own files outside its templates."""
    kept = {k: v for k, v in files.items() if not k.startswith("templates/") and k != "Chart.yaml"}

    def glob(pattern: object) -> Methods:
        text = str(pattern)
        return _files({k: v for k, v in kept.items() if _globbed(k, text)})

    def lines(name: object) -> list[str]:
        return kept.get(str(name), "").splitlines()

    def config() -> str:
        return str(FUNCTIONS["toYaml"]({k.rpartition("/")[2]: v for k, v in kept.items()}))

    return Methods(
        {
            "Get": lambda name: kept.get(str(name), ""),
            "GetBytes": lambda name: kept.get(str(name), ""),
            "Glob": glob,
            "Lines": lines,
            "AsConfig": lambda: config() if kept else "",
            "AsSecrets": lambda: config() if kept else "",
        },
        kept,
        empty=not kept,
    )


def _globbed(path: str, pattern: str) -> bool:
    """Whether a path meets a pattern whose ``*`` stops at ``/`` and ``**`` does not."""
    if len(pattern) > 200 or pattern.count("*") > 8:
        return False
    if "**" in pattern:
        return fnmatchcase(path, pattern.replace("**/", "*")) or fnmatchcase(path, pattern)
    return path.count("/") == pattern.count("/") and fnmatchcase(path, pattern)


def _unused_values(files: Iterable[str]) -> list[str]:
    names = [f for f in files if "/" not in f and re.fullmatch(r"values[._-].+\.ya?ml", f)]
    return sorted(names)


def render_chart(tree: Tree, directory: Path, given: ChartValues | None = None) -> ObjectSet:
    """Return the objects the chart in ``directory`` makes.

    Args:
        tree: The stack's files.
        directory: The chart, relative to the stack.
        given: Values files and settings that go over the chart's own.
    """
    out = ObjectSet()
    loader = _Loader(tree, out)
    files = loader.files_below(directory)
    chart = loader.chart(directory.as_posix(), files)
    if chart is None:
        return out
    given = given or ChartValues()
    prefix = "" if directory == Path() else f"{directory.as_posix()}/"
    out.files |= {prefix + n for n in ("Chart.yaml", "values.yaml") if n in chart.files}
    others = _unused_values(chart.files)
    if others and not given.files and not is_empty(chart.values):
        out.warn(
            "helm_values",
            f"{', '.join(others[:5])} not used; give the one you deploy with --var-file",
            f"{prefix}values.yaml",
        )
    _Render(loader, out, given).run(chart)
    return out
