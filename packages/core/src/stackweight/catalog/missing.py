"""What the catalog has no price for, as Markdown for the page "What is missing".

The report is deterministic. The page around it is written by hand, so the report goes between
two marks in it (:func:`put_between_marks`), and a test compares the checked-in page.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from importlib import resources
from typing import Final

from pydantic import BaseModel, ConfigDict

from stackweight.catalog.loader import Catalog
from stackweight.catalog.schema import CostComponent, CostModel, Gap
from stackweight.errors import StackweightError
from stackweight.estimate.derived import BACKUP_KEY, CREDITS_KEY, LOG_STORED_KEY
from stackweight.providers import PLATFORMS, PROVIDERS

__all__ = ["CLOUDS", "TypeList", "missing_report", "put_between_marks", "type_list"]

CLOUDS: Final = ("aws", "azure", "gcp")
"""The providers whose resource types are compared with their Terraform provider's."""
START: Final = "<!-- Made by `stackweight catalog missing`. Do not edit up to the end mark. -->"
END: Final = "<!-- End of what `stackweight catalog missing` makes. -->"

_WORKED_BY_ENGINE: Final = frozenset({BACKUP_KEY, CREDITS_KEY, LOG_STORED_KEY})
"""Figures the estimate itself works out for every resource that has them, without a rule."""
_GUIDE: Final = "../getting-started/estimate.md"


class TypeList(BaseModel):
    """The resource types a Terraform provider has documentation for.

    Attributes:
        provider: The provider's name in the registry, such as ``hashicorp/aws``.
        version: Its newest release at that commit.
        commit: The commit of its repository that was read.
        date: The day of that commit.
        types: The resource types.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str
    version: str
    commit: str
    date: str
    types: list[str]


def type_list(provider: str) -> TypeList:
    """Return the shipped list of resource types of a cloud."""
    file = resources.files("stackweight.catalog") / "provider_types" / f"{provider}.json"
    return TypeList.model_validate(json.loads(file.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class _Cloud:
    """What one provider's part of the catalog leaves open."""

    catalog: Catalog
    provider: str

    @cached_property
    def models(self) -> list[CostModel]:
        return [m for m in self.catalog.cost_models() if m.provider == self.provider]

    @cached_property
    def charges(self) -> list[tuple[CostModel, CostComponent]]:
        return [(m, c) for m in self.models for c in m.components]

    @cached_property
    def never_priced(self) -> list[tuple[CostModel, Gap]]:
        """Gaps of types that have no price in any shape."""
        return [(m, g) for m in self.models if not m.components for g in m.gaps]

    @cached_property
    def partly_priced(self) -> list[tuple[CostModel, Gap]]:
        """Gaps of types that have a price in other shapes."""
        return [(m, g) for m in self.models if m.components for g in m.gaps]

    @cached_property
    def by_usage(self) -> list[tuple[CostModel, CostComponent]]:
        return [(m, c) for m, c in self.charges if c.usage_keys and not c.skip_without_usage]

    @cached_property
    def asking(self) -> list[tuple[CostModel, CostComponent]]:
        """Charges with a figure that no rule works out."""
        return [(m, c) for m, c in self.by_usage if self._no_rule(m, c)]

    @cached_property
    def left_out(self) -> list[tuple[CostModel, CostComponent]]:
        """Charges that are in no total until somebody gives their figure."""
        return [(m, c) for m, c in self.charges if c.skip_without_usage and self._no_rule(m, c)]

    @cached_property
    def unchecked(self) -> list[tuple[CostModel, CostComponent]]:
        return [(m, c) for m, c in self.charges if c.filters_checked is None]

    def _no_rule(self, model: CostModel, charge: CostComponent) -> list[str]:
        ruled = {r.usage_key for r in self.catalog.usage_assumptions(model.type)}
        return [k for k in charge.usage_keys if k not in ruled | _WORKED_BY_ENGINE]


def missing_report(catalog: Catalog, lists: Mapping[str, TypeList] | None = None) -> str:
    """Return what the catalog has no price for, as Markdown.

    Args:
        catalog: The catalog to report on.
        lists: The resource types of each cloud; the shipped lists when not given.
    """
    known = catalog.known_types()
    given = {p: type_list(p) for p in CLOUDS} if lists is None else lists
    clouds = {p: _Cloud(catalog, p) for p in given}
    absent = {p: sorted(set(given[p].types) - known) for p in given}
    out = _summary(clouds, given, absent)
    for provider, cloud in clouds.items():
        out += _cloud_section(cloud, given[provider], absent[provider])
    out += _others(catalog, [p for p in PROVIDERS if p not in given])
    return "\n".join(out).rstrip() + "\n"


def put_between_marks(page: str, report: str) -> str:
    """Return ``page`` with ``report`` in place of what stands between the two marks.

    Raises:
        StackweightError: When the page lacks a mark.
    """
    before, start, rest = page.partition(START)
    _, end, after = rest.partition(END)
    if not start or not end:
        msg = f"the page has no place for the report: it needs the lines {START!r} and {END!r}"
        raise StackweightError(msg)
    return f"{before}{START}\n\n{report}\n{END}{after}"


def _summary(
    clouds: Mapping[str, _Cloud],
    lists: Mapping[str, TypeList],
    absent: Mapping[str, Sequence[str]],
) -> list[str]:
    rows: list[tuple[str, list[int]]] = [
        ("Resource types of the Terraform provider", [len(x.types) for x in lists.values()]),
        ("Not known: shown as not priced", [len(x) for x in absent.values()]),
        ("Known, but without a price", [_types(c.never_priced) for c in clouds.values()]),
        ("No price for some settings", [_types(c.partly_priced) for c in clouds.values()]),
        ("Charges in the catalog", [len(c.charges) for c in clouds.values()]),
        ("Billed by use, figure worked out", [_worked(c) for c in clouds.values()]),
        ("Billed by use, figure asked for", [len(c.asking) for c in clouds.values()]),
        ("Left out until you give a figure", [len(c.left_out) for c in clouds.values()]),
        (
            "Price filters never compared with a real price row",
            [len(c.unchecked) for c in clouds.values()],
        ),
    ]
    names = " | ".join(PLATFORMS[p].label for p in clouds)
    out = [f"| | {names} |", "| --- |" + " ---: |" * len(clouds)]
    out += [f"| {what} | {' | '.join(f'{n:,}' for n in counts)} |" for what, counts in rows]
    return out


def _types(gaps: Iterable[tuple[CostModel, Gap]]) -> int:
    return len({model.type for model, _ in gaps})


def _worked(cloud: _Cloud) -> int:
    return len(cloud.by_usage) - len(cloud.asking)


def _cloud_section(cloud: _Cloud, types: TypeList, absent: Sequence[str]) -> list[str]:
    out = [
        "",
        f"### {PLATFORMS[cloud.provider].label}",
        "",
        f"Compared with the documentation of `{types.provider}` of {types.date}, after version "
        f"{types.version}.",
    ]
    out += _box(f"Types that are not known: {len(absent)}", _names(absent), len(absent))
    never, partly = cloud.never_priced, cloud.partly_priced
    out += _box(f"Types without a price, and what to add: {_types(never)}", _gaps(never))
    out += _box(f"Settings without a price, in {_types(partly)} other types", _gaps(partly))
    out += _box(f"Charges that ask for a figure: {len(cloud.asking)}", _charges(cloud.asking))
    out += _box(
        f"Charges left out until you give a figure: {len(cloud.left_out)}",
        _charges(cloud.left_out),
    )
    out += _box(
        f"Price filters never compared with a real price row: {len(cloud.unchecked)}",
        _parts((m.type, c.id) for m, c in cloud.unchecked),
    )
    if worked := _worked(cloud):
        out += [
            "",
            f"The figures of {worked} charges are [worked out]({_GUIDE}#figures-nobody-gave).",
        ]
    return out


def _box(title: str, lines: Sequence[str], count: int | None = None) -> list[str]:
    """Return a closed box, or nothing when there is nothing in it."""
    if count == 0 or not lines:
        return []
    return ["", f'??? note "{title}"', "", *(f"    {line}" if line else "" for line in lines)]


def _names(types: Sequence[str]) -> list[str]:
    return [", ".join(f"`{t}`" for t in types)]


def _gaps(gaps: Iterable[tuple[CostModel, Gap]]) -> list[str]:
    """Return one row for each reason, with every type it holds for."""
    by_reason: defaultdict[str, list[str]] = defaultdict(list)
    for model, gap in gaps:
        types = by_reason[" ".join(gap.reason.split()).replace("|", "\\|")]
        if model.type not in types:
            types.append(model.type)
    if not by_reason:
        return []
    rows = [
        f"| {', '.join(f'`{t}`' for t in types)} | {reason[0].upper()}{reason[1:]} |"
        for reason, types in sorted(by_reason.items(), key=lambda x: x[1])
    ]
    return ["| Type | Why, and what to do |", "| --- | --- |", *rows]


def _charges(charges: Iterable[tuple[CostModel, CostComponent]]) -> list[str]:
    rows = [
        f"| `{m.type}` | `{c.id}` | {', '.join(f'`{k}`' for k in c.usage_keys)} |"
        for m, c in charges
    ]
    return ["| Type | Charge | Figure to give |", "| --- | --- | --- |", *rows] if rows else []


def _parts(parts: Iterable[tuple[str, str]]) -> list[str]:
    by_type: defaultdict[str, list[str]] = defaultdict(list)
    for type_, part in parts:
        by_type[type_].append(f"`{part}`")
    return [f"- `{t}`: {', '.join(names)}" for t, names in by_type.items()]


def _others(catalog: Catalog, providers: Iterable[str]) -> list[str]:
    rows = []
    for provider in providers:
        cloud = _Cloud(catalog, provider)
        gaps = _types([*cloud.never_priced, *cloud.partly_priced])
        if cloud.models:
            counts = (len(cloud.charges), gaps, len(cloud.asking), len(cloud.left_out))
            rows.append(f"| {PLATFORMS[provider].label} | {' | '.join(map(str, counts))} |")
    if not rows:
        return []
    return [
        "",
        "### Other services",
        "",
        "Their types were not compared with a list of the provider's.",
        "",
        "| Service | Charges | Types with something that has no price "
        "| Charges that ask for a figure | Left out until you give a figure |",
        "| --- | ---: | ---: | ---: | ---: |",
        *rows,
    ]
