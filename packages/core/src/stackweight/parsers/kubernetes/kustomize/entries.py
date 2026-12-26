"""Objects while an overlay is built: their data, and every name they have had.

An overlay may patch an object by the name it has now or by the one its base gave it, and
other objects refer to it by either. So an entry remembers its earlier names until the build
is done.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from stackweight.models.values import Origin
from stackweight.parsers.kubernetes.kustomize.data import child, copied
from stackweight.parsers.kubernetes.objects import CLUSTER_KINDS, KubeObject, as_object

__all__ = ["Entry", "Selector"]

_MAX_PATTERN: Final = 256
_RISKY: Final = re.compile(r"[*+}?]\)?[*+{?]|\([^)]*[*+}][^)]*\)[*+{]")
"""Nested repeats, which can take a regular expression very long."""


@dataclass(slots=True)
class Entry:
    """One object of a build.

    Attributes:
        data: The object, changed in place.
        origin: The file and line it comes from.
        past: Earlier ``(namespace, name)`` pairs.
    """

    data: dict[str, Any]
    origin: Origin
    past: list[tuple[str, str]] = field(default_factory=list)

    @classmethod
    def of(cls, item: KubeObject) -> Entry:
        """Return an entry with its own copy of the object's data."""
        return cls(copied(item.data), item.origin)

    def copy(self) -> Entry:
        """Return an entry that shares nothing with this one."""
        return Entry(copied(self.data), self.origin, list(self.past))

    @property
    def group(self) -> str:
        """The API group; empty for the core group."""
        return str(self.data.get("apiVersion") or "").rpartition("/")[0]

    @property
    def version(self) -> str:
        """The API version without its group."""
        return str(self.data.get("apiVersion") or "").rpartition("/")[2]

    @property
    def kind(self) -> str:
        """The kind."""
        return str(self.data.get("kind") or "")

    @property
    def metadata(self) -> dict[str, Any]:
        """``metadata``, made when missing."""
        return child(self.data, "metadata")

    @property
    def name(self) -> str:
        """The name it has now."""
        found = self.metadata
        return str(found.get("name") or found.get("generateName") or "")

    @property
    def namespace(self) -> str:
        """The namespace it has now, ``default`` when it names none."""
        if self.kind in CLUSTER_KINDS:
            return ""
        return str(self.metadata.get("namespace") or "default")

    def names(self) -> list[tuple[str, str]]:
        """Return the pair it has now and every earlier one."""
        return [(self.namespace, self.name), *self.past]

    def remember(self) -> None:
        """Keep the current name before it changes."""
        now = (self.namespace, self.name)
        if now not in self.past:
            self.past.append(now)

    def item(self) -> KubeObject | str:
        """Return the finished object, or why it is not one any more."""
        return as_object(self.data, self.origin)


def _pattern(text: object) -> re.Pattern[str] | None:
    """Return the anchored expression a selector gives; ``None`` when it takes everything."""
    if not isinstance(text, str) or not text:
        return None
    if len(text) > _MAX_PATTERN or _RISKY.search(text):
        return re.compile(re.escape(text))
    try:
        return re.compile(text)
    except re.error:
        return re.compile(re.escape(text))


def _labels_match(selector: object, labels: Mapping[str, Any]) -> bool:
    """Whether ``labels`` meet a selector such as ``app=web,tier!=cache,env in (a,b)``."""
    if not isinstance(selector, str) or not selector.strip():
        return True
    for part in re.split(r",(?![^(]*\))", selector):
        rule = part.strip()
        listed = re.fullmatch(r"([^\s()=!]+)\s+(in|notin)\s+\(([^)]*)\)", rule)
        if listed is not None:
            inside = str(labels.get(listed[1])) in {v.strip() for v in listed[3].split(",")}
            if inside != (listed[2] == "in"):
                return False
        elif "!=" in rule:
            key, _, value = rule.partition("!=")
            if str(labels.get(key.strip())) == value.strip():
                return False
        elif "=" in rule:
            key, _, value = rule.partition("=")
            if str(labels.get(key.strip())) != value.lstrip("=").strip():
                return False
        elif rule.startswith("!"):
            if rule[1:].strip() in labels:
                return False
        elif rule not in labels:
            return False
    return True


class Selector:
    """A patch's or replacement's ``target``: group, version, kind, name, labels.

    Args:
        target: The mapping in the kustomization.
        exact: Whether all are plain texts and not expressions, as a replacement's source.
    """

    def __init__(self, target: Mapping[str, Any], *, exact: bool = False) -> None:
        """Read the selector's fields."""
        self._types = {k: target.get(k) for k in ("group", "version", "kind")}
        self._labels = target.get("labelSelector")
        self._annotations = target.get("annotationSelector")
        self._names = [target.get("namespace"), target.get("name")]
        self._patterns = None if exact else [_pattern(n) for n in self._names]
        # A patch's target may pick several kinds, as in "Deployment|StatefulSet".
        self._kinds = {} if exact else {k: _pattern(v) for k, v in self._types.items()}

    def _named(self, pair: tuple[str, str]) -> bool:
        if self._patterns is not None:
            return all(
                p is None or p.fullmatch(v) for p, v in zip(self._patterns, pair, strict=True)
            )
        return all(w in (None, "", v) for w, v in zip(self._names, pair, strict=True))

    def matches(self, entry: Entry) -> bool:
        """Whether ``entry`` is meant, by the name it has or had."""
        have = {"group": entry.group, "version": entry.version, "kind": entry.kind}
        for key, wanted in self._types.items():
            pattern = self._kinds.get(key)
            if wanted not in (None, "", have[key]) and not (
                pattern is not None and pattern.fullmatch(have[key])
            ):
                return False
        if not any(self._named(pair) for pair in entry.names()):
            return False
        labels, notes = entry.metadata.get("labels"), entry.metadata.get("annotations")
        return _labels_match(
            self._labels, labels if isinstance(labels, dict) else {}
        ) and _labels_match(self._annotations, notes if isinstance(notes, dict) else {})

    def of(self, entries: Iterable[Entry]) -> list[Entry]:
        """Return the entries it selects."""
        return [e for e in entries if self.matches(e)]
