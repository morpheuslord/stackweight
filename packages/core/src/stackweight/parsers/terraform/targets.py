"""Find the resources that each argument of a block points at.

Two things say it. The expression names resources, directly or through a local value, an input or
an output, which may stand for a whole table of them. The evaluated value holds the references
that are left once the table was read (:mod:`stackweight.parsers.terraform.pointing`), so it says
which row was meant.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from stackweight.models.resource import Resource
from stackweight.parsers.terraform.evaluator import TerraformEvaluator
from stackweight.parsers.terraform.expand import ExpandedInstance
from stackweight.parsers.terraform.hclvalues import HclValue
from stackweight.parsers.terraform.loader import BLOCK_MARKER, LABELS_KEY
from stackweight.parsers.terraform.pointing import joined, pointed_at
from stackweight.parsers.terraform.references import Reference, find_references
from stackweight.parsers.terraform.scope import Preevaluated, Scope

type TargetResolver = Callable[[Reference, Scope], list[str]]

_NO_TARGETS = frozenset({"lifecycle", "provisioner", "connection", "provider"})
_THROUGH_OTHERS = ("local.", "var.", "module.", "each.")


@dataclass(slots=True)
class _Found:
    """What the expressions of one instance name so far.

    Attributes:
        paths: the addresses per argument path.
        direct: the paths and addresses that an expression names itself, not through a local
            value, an input, an output or ``each``.
    """

    paths: dict[str, list[str]] = field(default_factory=dict)
    direct: set[tuple[str, str]] = field(default_factory=set)


@dataclass(frozen=True, slots=True)
class TargetFinder:
    """Finds the targets of instances of one module."""

    evaluator: TerraformEvaluator
    resolve: TargetResolver
    resources: Mapping[str, Resource]

    def targets(
        self, inst: ExpandedInstance, values: Mapping[str, HclValue]
    ) -> dict[str, list[str]]:
        """Return the addresses per argument path (``subnet_id``, ``network_interface.network``).

        Args:
            inst: the resource, data source or module call.
            values: what its arguments evaluate to.
        """
        found = _Found()
        expansion = inst.count_attribute
        if expansion is not None:
            source = inst.each_source if inst.each_source is not None else inst.count_expression
            self._collect(found, expansion, source, inst)
        for key, expr in inst.body.items():
            if key in _NO_TARGETS:
                continue
            self._collect(found, key, expr, inst)
            parts: dict[str, None] = {}
            for sub, sub_expr in _nested(expr):
                self._collect(found, f"{key}.{sub}", sub_expr, inst)
                parts[sub] = None
            self._point(found.paths, key, values.get(key), parts)
        self._keep_own(found, inst, values)
        return {path: addresses for path, addresses in found.paths.items() if addresses}

    def _collect(self, found: _Found, path: str, expr: object, inst: ExpandedInstance) -> None:
        addresses = found.paths.setdefault(path, [])
        prune = functools.partial(self.evaluator.evaluate_node, scope=inst.scope)
        for ref in find_references(expr, prune):
            refs = [ref]
            if ref.key == "each.value" and inst.each_source is not None:
                refs = find_references(inst.each_source, prune)
            for address in (a for r in refs for a in self.resolve(r, inst.scope)):
                if address not in addresses:
                    addresses.append(address)
                if not ref.key.startswith(_THROUGH_OTHERS):
                    found.direct.add((path, address))

    def _point(
        self, paths: dict[str, list[str]], key: str, value: HclValue, parts: Iterable[str]
    ) -> None:
        """Bring in what the value of an argument, and of each part of its blocks, points at."""
        inside: set[str] = set()
        for part in parts:
            path = f"{key}.{part}"
            paths[path] = joined(paths[path], _part_of(value, part), self._kind_of)
            inside.update(paths[path])
        whole = joined(paths[key], value, self._kind_of)
        paths[key] = self._without_others(whole, inside)

    def _keep_own(
        self, found: _Found, inst: ExpandedInstance, values: Mapping[str, HclValue]
    ) -> None:
        """Leave out what only other rows of a table point at.

        ``element(local.servers, count.index).name`` names all that ``local.servers`` holds, and
        so does the ``count`` made from it. The values say which subnet, template or network is
        this instance's own.
        """
        expansion = inst.count_attribute
        entry = None if inst.scope.each is None else inst.scope.each.get("value")
        own = {a for v in (*values.values(), entry) for a in pointed_at(v)}
        own = {a for a in own if self._kind_of(a) is not None}
        kinds = {self._kind_of(a) for a in own}
        for path, addresses in found.paths.items():
            found.paths[path] = [
                a
                for a in addresses
                if a in own or (path, a) in found.direct or self._kind_of(a) not in kinds
            ]
        if expansion is not None:
            rest = {a for p, addresses in found.paths.items() if p != expansion for a in addresses}
            others = inst.each_targets - own
            table = [a for a in found.paths[expansion] if a not in others]
            found.paths[expansion] = self._without_others(table, rest)

    def _without_others(self, addresses: Iterable[str], own: set[str]) -> list[str]:
        """Return the addresses without those of a type that ``own`` has others of."""
        kinds = {self._kind_of(a) for a in own}
        return [a for a in addresses if a in own or self._kind_of(a) not in kinds]

    def _kind_of(self, address: str) -> str | None:
        found = self.resources.get(address)
        return None if found is None else found.type


def _part_of(value: HclValue, path: str) -> HclValue:
    """Return what every block of ``value`` has at a dotted path."""
    for name in path.split("."):
        blocks = value if isinstance(value, list) else [value]
        found: list[HclValue] = []
        for block in blocks:
            item = block.get(name) if isinstance(block, dict) else None
            found.extend(item if isinstance(item, list) else [] if item is None else [item])
        value = found
    return value


def _nested(expr: object, inside: tuple[str, ...] = ()) -> list[tuple[str, object]]:
    """Attributes of nested blocks at any depth, as dotted paths.

    Placement uses them to find ``network_interface.ip_configuration.subnet_id``. ``inside``
    names the iterators of the ``dynamic`` blocks around ``expr``.
    """
    items: list[tuple[str, object]] = []
    if not isinstance(expr, list):
        return items
    for block in expr:
        if isinstance(block, dict) and block.get(BLOCK_MARKER) is True:
            items.extend(_of_block(block, inside))
        elif isinstance(block, Preevaluated) and isinstance(block.source, dict):
            items.extend(_of_dynamic(block.source, inside))
    return items


def _of_block(block: dict[str, object], inside: tuple[str, ...]) -> list[tuple[str, object]]:
    items: list[tuple[str, object]] = []
    for key, value in block.items():
        if key == "dynamic" and isinstance(value, list):
            for spec in value:
                name = _iterator(spec)[0]
                items.append((name, _without(inside, spec)))
                items.extend((f"{name}.{sub}", e) for sub, e in _of_dynamic(spec, inside))
        elif not key.startswith("__"):
            items.append((key, _without(inside, value)))
            items.extend((f"{key}.{sub}", inner) for sub, inner in _nested(value, inside))
    return items


def _of_dynamic(spec: dict[str, object], inside: tuple[str, ...]) -> list[tuple[str, object]]:
    """Attributes of what a ``dynamic`` block makes, each with its own expression only.

    What its ``for_each`` points at belongs to the block as a whole.
    """
    content = spec.get("content")
    blocks = content if isinstance(content, list) else []
    around = (*inside, _iterator(spec)[1])
    return [i for b in blocks if isinstance(b, dict) for i in _of_block(b, around)]


def _iterator(spec: dict[str, object]) -> tuple[str, str]:
    """Return the name of the blocks a ``dynamic`` block makes, and of its iterator."""
    labels = spec.get(LABELS_KEY)
    label = str(labels[0]) if isinstance(labels, list) and labels else ""
    iterator = spec.get("iterator")
    return label, iterator if isinstance(iterator, str) else label


def _without(iterators: tuple[str, ...], expr: object) -> object:
    """Wrap an expression so that a walk leaves out references to these iterators."""
    for name in reversed(iterators):
        expr = {LABELS_KEY: [name], "content": [{"value": expr}]}
    return expr
