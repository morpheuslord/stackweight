"""Finding the capacity of a resource on a dimension.

Among the entries for a dimension, an entry applies to a resource when every key in its
``match`` equals the resource's value. The entry matching the most keys wins; ties go to the
newest ``source.retrieved``, then to the lowest id, so the choice is deterministic. A formula
entry whose inputs are not known (no instance specification, an unknown attribute) is skipped
in favour of the next one.

:meth:`LibraryBenchmarks.lookup` and :meth:`LayeredBenchmarks.lookup` return an
:class:`~stackweight.models.values.Unknown` with reasons when nothing applies;
``capacity`` returns None in that case, as :class:`BenchmarkSource` requires.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from functools import lru_cache
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any, Final, Protocol, runtime_checkable

from pydantic import ValidationError

from stackweight.benchmarks.model import BenchmarkEntry, CapacityFigure, FigureSource
from stackweight.errors import StackweightError
from stackweight.expr import ExpressionError
from stackweight.load.operations import Dimension
from stackweight.models.resource import Resource
from stackweight.models.values import JSONValue, Unknown
from stackweight.pricing.source import InstanceSpec
from stackweight.yamlsafe import YamlLoadError, load_yaml

__all__ = [
    "NO_SPEC",
    "BenchmarkLoadError",
    "BenchmarkSource",
    "LayeredBenchmarks",
    "LibraryBenchmarks",
    "benchmarks_in",
    "load_entries",
]

NO_SPEC: Final = "no instance specification for this resource"
"""Why a server's capacity is not known: its size comes with its price, and there is none."""


class BenchmarkLoadError(StackweightError):
    """Benchmark entries could not be loaded.

    Attributes:
        issues: ``(where, message)`` for every problem found.
    """

    def __init__(self, issues: list[tuple[str, str]]) -> None:
        """Create the error from ``issues``."""
        self.issues = issues
        first = f"{issues[0][0]}: {issues[0][1]}" if issues else "invalid benchmark entries"
        more = f" (and {len(issues) - 1} more)" if len(issues) > 1 else ""
        super().__init__(first + more)


class BenchmarkSource(Protocol):
    """Where capacity figures come from."""

    def capacity(
        self, resource: Resource, dimension: Dimension, spec: InstanceSpec | None
    ) -> CapacityFigure | None:
        """Return the capacity of ``resource`` on ``dimension``, or None when none applies."""
        ...


@runtime_checkable
class _Explains(Protocol):
    def lookup(
        self, resource: Resource, dimension: Dimension, spec: InstanceSpec | None
    ) -> CapacityFigure | Unknown: ...


def _resource_value(resource: Resource, key: str) -> JSONValue | Unknown:
    if key == "provider":
        return resource.provider
    if key == "type":
        return resource.type
    attr = resource.placement.region if key == "region" else resource.attributes.get(key)
    if attr is None:
        return Unknown.of(f"{key} not set")
    if attr.is_unknown:
        return Unknown.of(attr.reason or f"{key} not known")
    return attr.value


def _specificity(entry: BenchmarkEntry, resource: Resource) -> int | None:
    for key, wanted in entry.match.items():
        got = _resource_value(resource, key)
        if isinstance(got, Unknown) or got != wanted:
            return None
    return len(entry.match)


def _attrs(resource: Resource) -> dict[str, Any]:
    return {
        name: Unknown.of(attr.reason or f"{name} not known") if attr.is_unknown else attr.value
        for name, attr in resource.attributes.items()
    }


def _figure(
    entry: BenchmarkEntry, resource: Resource, spec: InstanceSpec | None
) -> CapacityFigure | Unknown:
    expression = entry.expression
    if expression is None:
        value: float = entry.capacity or 0.0
    else:
        activation: dict[str, Any] = {
            "spec": spec.model_dump() if spec is not None else Unknown.of(NO_SPEC),
            "attrs": _attrs(resource),
        }
        try:
            result = expression.evaluate(activation)
        except ExpressionError as e:
            return Unknown.of(f"benchmark {entry.id}: {e.message}")
        if isinstance(result, Unknown):
            return Unknown(frozenset(f"benchmark {entry.id}: {r}" for r in result.reasons))
        if isinstance(result, bool) or not isinstance(result, int | float) or result <= 0:
            return Unknown.of(f"benchmark {entry.id}: formula gave {result!r}, not a capacity")
        value = float(result)
    return CapacityFigure(
        value=value,
        entry_id=entry.id,
        method=entry.method,
        source=FigureSource(**entry.source.model_dump()),
        unit=entry.unit,
        scope=entry.scope,
    )


class LibraryBenchmarks:
    """A set of benchmark entries, such as the built-in library or a project's imports."""

    def __init__(self, entries: Iterable[BenchmarkEntry]) -> None:
        """Index ``entries`` by dimension.

        Raises:
            BenchmarkLoadError: When two entries share an id.
        """
        self._entries: list[BenchmarkEntry] = []
        self._by_dimension: dict[Dimension, list[BenchmarkEntry]] = {}
        seen: set[str] = set()
        issues: list[tuple[str, str]] = []
        for entry in entries:
            if entry.id in seen:
                issues.append((entry.id, "more than one entry has this id"))
                continue
            seen.add(entry.id)
            self._entries.append(entry)
            self._by_dimension.setdefault(entry.dimension, []).append(entry)
        if issues:
            raise BenchmarkLoadError(issues)

    @property
    def entries(self) -> list[BenchmarkEntry]:
        """Every entry, in load order."""
        return list(self._entries)

    @classmethod
    def load_builtin(cls) -> LibraryBenchmarks:
        """Load the library that ships in ``stackweight/benchmarks/data``."""
        return cls(_builtin_entries())

    @classmethod
    def load_dir(cls, path: Path) -> LibraryBenchmarks:
        """Load every ``*.yaml`` file under ``path``.

        Raises:
            BenchmarkLoadError: When a file is not valid or ids repeat.
        """
        return cls(_load_tree(path, path.name))

    def lookup(
        self, resource: Resource, dimension: Dimension, spec: InstanceSpec | None
    ) -> CapacityFigure | Unknown:
        """Return the best capacity figure, or an ``Unknown`` saying why there is none."""
        ranked: list[tuple[int, int, str, BenchmarkEntry]] = []
        for entry in self._by_dimension.get(dimension, ()):
            score = _specificity(entry, resource)
            if score is not None:
                ranked.append((-score, -entry.source.retrieved.toordinal(), entry.id, entry))
        if not ranked:
            return Unknown.of(f"no benchmark for {resource.type} on {dimension.value}")
        reasons: set[str] = set()
        for *_, entry in sorted(ranked, key=lambda item: item[:3]):
            figure = _figure(entry, resource, spec)
            if isinstance(figure, CapacityFigure):
                return figure
            reasons |= figure.reasons
        return Unknown(frozenset(reasons))

    def capacity(
        self, resource: Resource, dimension: Dimension, spec: InstanceSpec | None
    ) -> CapacityFigure | None:
        """Return the best capacity figure, or None."""
        found = self.lookup(resource, dimension, spec)
        return found if isinstance(found, CapacityFigure) else None


class LayeredBenchmarks:
    """A project's own entries over a base source; a matching project entry always wins."""

    def __init__(self, project_entries: Sequence[BenchmarkEntry], base: BenchmarkSource) -> None:
        """Layer ``project_entries`` over ``base``."""
        self._project = LibraryBenchmarks(project_entries)
        self._base = base

    @property
    def entries(self) -> list[BenchmarkEntry]:
        """The project's entries, then the base's when the base can list them."""
        base = getattr(self._base, "entries", None)
        return self._project.entries + (list(base) if isinstance(base, list) else [])

    def lookup(
        self, resource: Resource, dimension: Dimension, spec: InstanceSpec | None
    ) -> CapacityFigure | Unknown:
        """Return the project's figure if one applies, else the base's."""
        found = self._project.lookup(resource, dimension, spec)
        if isinstance(found, CapacityFigure):
            return found
        if isinstance(self._base, _Explains):
            return self._base.lookup(resource, dimension, spec)
        figure = self._base.capacity(resource, dimension, spec)
        if figure is not None:
            return figure
        return Unknown.of(f"no benchmark for {resource.type} on {dimension.value}")

    def capacity(
        self, resource: Resource, dimension: Dimension, spec: InstanceSpec | None
    ) -> CapacityFigure | None:
        """Return the project's figure if one applies, else the base's, or None."""
        found = self.lookup(resource, dimension, spec)
        return found if isinstance(found, CapacityFigure) else None


def benchmarks_in(directory: Path) -> BenchmarkSource:
    """Return the figures of a folder of one's own, as a project uses them.

    What was measured (``user_measured``) goes before every other figure. The others are those
    of the folder, or the shipped library when the folder holds measurements alone.

    Raises:
        BenchmarkLoadError: When a file is not valid or ids repeat.
    """
    found = LibraryBenchmarks.load_dir(directory)
    measured = [e for e in found.entries if e.method == "user_measured"]
    if not measured:
        return found
    others = [e for e in found.entries if e.method != "user_measured"]
    base = LibraryBenchmarks(others) if others else LibraryBenchmarks.load_builtin()
    return LayeredBenchmarks(measured, base)


def load_entries(text: str, where: str = "entries") -> list[BenchmarkEntry]:
    """Parse a YAML list of benchmark entries.

    Args:
        text: The YAML document.
        where: A name for the document, used in issue locations.

    Returns:
        The entries, in document order.

    Raises:
        BenchmarkLoadError: With every problem found.
    """
    try:
        data = load_yaml(text)
    except YamlLoadError as e:
        raise BenchmarkLoadError([(where, str(e))]) from None
    if data is None:
        return []
    if not isinstance(data, list):
        raise BenchmarkLoadError([(where, "a benchmark file is a list of entries")])
    entries: list[BenchmarkEntry] = []
    issues: list[tuple[str, str]] = []
    for index, item in enumerate(data):
        try:
            entries.append(BenchmarkEntry.model_validate(item))
        except ValidationError as e:
            for error in e.errors(include_url=False):
                loc = ".".join(str(part) for part in error["loc"])
                message = str(error["msg"]).removeprefix("Value error, ")
                issues.append((f"{where}[{index}]" + (f".{loc}" if loc else ""), message))
    if issues:
        raise BenchmarkLoadError(issues)
    return entries


@lru_cache(maxsize=1)
def _builtin_entries() -> tuple[BenchmarkEntry, ...]:
    """Read the shipped files once: they do not change while the program runs."""
    return tuple(_load_tree(files("stackweight.benchmarks") / "data", "data"))


def _load_tree(root: Traversable, name: str) -> list[BenchmarkEntry]:
    if not root.is_dir():
        return []
    entries: list[BenchmarkEntry] = []
    issues: list[tuple[str, str]] = []
    stack: list[tuple[Traversable, str]] = [(root, name)]
    files_found: list[tuple[str, Traversable]] = []
    while stack:
        folder, rel = stack.pop()
        for child in folder.iterdir():
            child_rel = f"{rel}/{child.name}"
            if child.is_dir():
                stack.append((child, child_rel))
            elif child.name.endswith(".yaml"):
                files_found.append((child_rel, child))
    for rel, item in sorted(files_found, key=lambda pair: pair[0]):
        try:
            entries += load_entries(item.read_text(encoding="utf-8-sig"), rel)
        except UnicodeDecodeError:
            issues.append((rel, "it is not UTF-8 text. Save it as UTF-8"))
        except BenchmarkLoadError as e:
            issues += e.issues
    if issues:
        raise BenchmarkLoadError(issues)
    return entries
