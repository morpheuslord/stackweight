"""Works out usage figures nobody gave, from the stack, its load and the catalog's rules.

Some charges need a figure that neither the load nor a person gave: how many configuration
items AWS Config records, how many bytes a flow log writes. The catalog's
``usage_assumptions.yaml`` says how to work such a figure out of the stack, with the lowest and
highest figure to expect and the reason. :func:`work_out` runs the rules until nothing new is
found, so a rule may use a figure another rule gave, and between the rules it follows the links
between resources (:mod:`stackweight.estimate.usage_links`). A figure that is there already always
wins, and a rule that cannot be worked out leaves the figure asked for.

The low and the high figure are worked out apart, from the low and high figures a rule reads,
so doubts add up along a chain.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from stackweight.catalog import Catalog
from stackweight.catalog.activation import plain_value
from stackweight.catalog.filters import cached_expression
from stackweight.catalog.schema import UsageAssumption
from stackweight.estimate.inputs import EstimateGraph, ResourceFacts
from stackweight.estimate.machine import machine_spec, machine_type_name
from stackweight.estimate.model import UsageFigure, UsageMap
from stackweight.expr import ExpressionError
from stackweight.models.resource import Resource
from stackweight.models.values import Unknown
from stackweight.pricing.source import PriceSource
from stackweight.units import NUMBER_TEXT

__all__ = ["ENDS", "Finding", "Link", "StackFacts", "WorkedOut", "work_out"]

ENDS: Final = ("mid", "low", "high")
"""The three figures worked out: the expected one, the lowest and the highest."""
_LOAD: Final = frozenset({"requests_per_month", "bytes_out_per_month"})
"""What rules read under ``stack`` that follows the load; the rest of it is the stack's own."""
_USUAL_VCPUS: Final = 2.0
"""vCPUs counted for a machine whose published size is not known."""
_NAMED_TYPES: Final = re.compile(r"stack\.types\[\s*['\"]([a-z0-9_]+)['\"]\s*\]")
_MACHINES: Final[dict[str, tuple[str, ...]]] = {
    "aws_instance": (),
    "aws_autoscaling_group": ("desired_capacity", "min_size"),
    "aws_eks_node_group": ("scaling_config.desired_size",),
    "azurerm_linux_virtual_machine": (),
    "azurerm_windows_virtual_machine": (),
    "azurerm_virtual_machine": (),
    "azurerm_linux_virtual_machine_scale_set": ("instances",),
    "azurerm_windows_virtual_machine_scale_set": ("instances",),
    "azurerm_orchestrated_virtual_machine_scale_set": ("instances",),
    "azurerm_kubernetes_cluster": ("default_node_pool.node_count",),
    "azurerm_kubernetes_cluster_node_pool": ("node_count",),
    "google_compute_instance": (),
    "google_compute_instance_group_manager": ("target_size",),
    "google_compute_region_instance_group_manager": ("target_size",),
    "google_container_node_pool": ("node_count", "initial_node_count"),
}
"""Virtual machines, and the attributes that say how many of them there are (one when none)."""
_KUBERNETES: Final = frozenset(
    {
        "aws_eks_node_group",
        "azurerm_kubernetes_cluster",
        "azurerm_kubernetes_cluster_node_pool",
        "google_container_node_pool",
    }
)
"""Those of them whose machines are the nodes of a cluster."""


@dataclass(frozen=True, slots=True)
class Finding:
    """A figure a rule or a link worked out: the expected, lowest and highest one, and why."""

    address: str
    key: str
    mid: float
    low: float
    high: float
    reason: str
    reference: str

    def at(self, end: str) -> float:
        """Return the figure at one of :data:`ENDS`."""
        return {"mid": self.mid, "low": self.low, "high": self.high}[end]

    def figure(self) -> UsageFigure:
        """Return it as a line item shows it."""
        return UsageFigure(
            key=self.key,
            value=self.mid,
            low=self.low,
            high=self.high,
            reason=self.reason,
            reference=self.reference,
        )


_PARTS: Final[dict[str, tuple[str, str, str]]] = {
    "aws_guardduty_detector": ("aws_guardduty_detector_feature", "name", "enabled_features"),
}
"""Settings written as resources of their own: the type, what names one, and the attribute the
rules read the names of the enabled ones from."""


class Link(Protocol):
    """Follows links between resources."""

    touches: frozenset[str]
    """Every resource whose figures it may read or give."""

    def __call__(self, at: Mapping[str, UsageMap], found: set[tuple[str, str]], /) -> list[Finding]:
        """Return what follows from the usage at each end, given the pairs worked out."""
        ...


@dataclass(slots=True)
class WorkedOut:
    """The usage at each of :data:`ENDS`, and the figures in it that were worked out."""

    usage: dict[str, UsageMap]
    found: dict[tuple[str, str], Finding]


@dataclass(frozen=True, slots=True)
class _Rules:
    """Rules of one resource, and the names of all they read or give.

    Rules read no other resource's figures, so the same figures of their own and the same load
    always give the same findings.
    """

    rules: tuple[UsageAssumption, ...]
    usage: tuple[str, ...]
    load: tuple[str, ...]
    given: dict[tuple[object, ...], tuple[Finding, ...]] = field(default_factory=dict)
    """What they gave before, by the figures and the load they read."""

    @classmethod
    def of(cls, rules: Sequence[UsageAssumption]) -> _Rules:
        """Gather what ``rules`` read."""
        read = [_references(rule) for rule in rules]
        usage = {name for names in read for name in names["usage"]}
        return cls(
            tuple(rules),
            tuple(sorted(usage | {rule.usage_key for rule in rules})),
            tuple(sorted({name for names in read for name in names["stack"]} & _LOAD)),
        )


@dataclass(slots=True)
class _Alone:
    """A resource that no link touches: its figures follow from its own rules, once and for all."""

    at_once: _Rules
    waiting: tuple[_Rules, ...]
    read: _Rules
    """All of its rules."""


class StackFacts:
    """What the rules read of a stack, and which rule applies to which resource.

    It is found once per graph: a sweep works figures out at every point from the same stack.

    Args:
        graph: The stack.
        catalog: The catalog with the rules.
        prices: Gives the size of the machines.
        excluded: Addresses switched off, which nothing counts.
        links: What follows the links between resources, after the rules of each round.
    """

    def __init__(
        self,
        graph: EstimateGraph,
        catalog: Catalog,
        prices: PriceSource,
        excluded: frozenset[str],
        links: Sequence[Link] = (),
    ) -> None:
        """Go through the graph's resources."""
        self.links = links
        self.facts: dict[str, ResourceFacts] = {}
        self.provider: dict[str, str] = {}
        self.rules: dict[str, _Rules] = {}
        """The rules of each resource that a link touches, but for those that test for a figure."""
        self.waiting: list[dict[str, _Rules]] = []
        """Rules that test for a figure, in the order of the file, each by resource."""
        self.alone: dict[str, _Alone] = {}
        self.loaded: set[str] = set()
        """Those of them with a rule that reads the load."""
        self.unloaded: dict[tuple[str, ...], WorkedOut] = {}
        """What the resources in ``alone`` give that read no load, where nothing was given, by the
        ends it was worked out for. Shared: never changed."""
        self._stacks: dict[str, dict[str, Any]] = {}
        waiting: dict[int, dict[str, _Rules]] = {}
        touched = frozenset[str]().union(*(link.touches for link in links))
        order = {id(u.item): i for i, u in enumerate(catalog.content.usage_assumptions)}
        named: dict[str, set[str]] = {}
        for located in catalog.content.usage_assumptions:
            texts = f"{located.item.value} {located.item.when or ''}"
            named.setdefault(located.provider, set()).update(_NAMED_TYPES.findall(texts))
        for provider, names in named.items():
            self._stacks[provider] = {
                "resources": 0,
                "types": dict.fromkeys(sorted(names), 0),
                "vcpus": 0.0,
                "machines": 0.0,
                "node_vcpus": 0.0,
            }
        for address in sorted(graph.resources):
            resource = graph.resources[address]
            mine = self._stacks.get(resource.provider)
            if mine is None or resource.mode == "data" or address in excluded:
                continue
            if resource.derived_from is None:
                mine["resources"] += 1
                mine["types"][resource.type] = mine["types"].get(resource.type, 0) + 1
            rules = catalog.usage_assumptions(resource.type)
            if not rules and resource.type not in _MACHINES:
                continue
            facts = ResourceFacts(resource, graph)
            if resource.type in _PARTS:
                part, name, attribute = _PARTS[resource.type]
                facts.attrs[attribute] = _enabled(graph, part, name, facts.region)
            if resource.type in _MACHINES:
                count, size = _machines(resource, facts, prices)
                mine["vcpus"] += count * size
                if resource.type in _KUBERNETES:
                    mine["node_vcpus"] += count * size
                else:
                    mine["machines"] += count
            self.facts[address] = facts
            self.provider[address] = resource.provider
            at_once = _Rules.of([rule for rule in rules if not _waits(rule)])
            later = [rule for rule in rules if _waits(rule)]
            if address in touched:
                self.rules[address] = at_once
                for rule in later:
                    waiting.setdefault(id(rule), {})[address] = _Rules.of([rule])
            elif rules:
                later.sort(key=lambda rule: order[id(rule)])
                each = tuple(_Rules.of([rule]) for rule in later)
                alone = self.alone[address] = _Alone(at_once, each, _Rules.of(rules))
                if alone.read.load:
                    self.loaded.add(address)
        for located in catalog.content.usage_assumptions:
            if (applied := waiting.pop(id(located.item), None)) is not None:
                self.waiting.append(applied)

    def stack(self, provider: str, load: Mapping[str, float]) -> dict[str, Any]:
        """Return ``stack`` as the rules of ``provider`` read it."""
        return {**self._stacks[provider], **load}


def work_out(
    facts: StackFacts,
    usage: UsageMap,
    *,
    requests_per_month: float | None = None,
    bytes_out_per_month: float | None = None,
    month_hours: float,
    ends: bool = True,
) -> WorkedOut:
    """Return the usage with the figures that can be worked out added to it.

    Args:
        facts: The stack and its rules.
        usage: The figures that are known, which stay as they are.
        requests_per_month: Requests the load brings, when there is a load.
        bytes_out_per_month: Bytes the load sends out of the stack, when there is a load.
        month_hours: Hours in the month.
        ends: Work the lowest and highest figures out too.
    """
    names = ENDS if ends else ENDS[:1]
    at = {name: {a: dict(figures) for a, figures in usage.items()} for name in names}
    given = {"requests_per_month": requests_per_month, "bytes_out_per_month": bytes_out_per_month}
    load = {name: value for name, value in given.items() if value is not None}
    run = _Run(facts, at, load, month_hours)
    run.settle_alone()
    # Every round but the last finds a figure, and no figure is found twice.
    while True:
        new = run.rules(facts.rules, run.untried)
        for link in facts.links:
            new += run.add(link(at, set(run.found)))
        # A rule that tests for a figure waits until nothing else can still give it.
        if not new and not any(map(run.rules, facts.waiting, run.untried_waiting)):
            break
    return WorkedOut(at, run.found)


@dataclass(slots=True)
class _Run:
    """One run of the rules over a stack."""

    facts: StackFacts
    at: dict[str, UsageMap]
    load: dict[str, float]
    month_hours: float
    found: dict[tuple[str, str], Finding] = field(default_factory=dict)
    untried: set[str] = field(init=False)
    """Resources whose figures changed since their rules were last tried."""
    untried_waiting: list[set[str]] = field(init=False)
    """The same for each rule that waits."""

    def __post_init__(self) -> None:
        """Start with every resource to try."""
        self.untried = set(self.facts.rules)
        self.untried_waiting = [set(applied) for applied in self.facts.waiting]

    def rules(self, rules: Mapping[str, _Rules], untried: set[str]) -> int:
        """Try the rules of the ``untried`` resources once; return how many figures they gave."""
        new = 0
        tried = sorted(untried)
        untried.clear()
        for address in tried:
            if findings := self._findings(address, rules[address]):
                new += self.add(findings)
        return new

    def settle_alone(self) -> None:
        """Work out the resources that no link touches."""
        ends = tuple(self.at)
        kept = self.facts.unloaded.get(ends)
        if kept is None:
            kept = self.facts.unloaded[ends] = self._unloaded(ends)
        given = self.facts.alone.keys() & self.at["mid"].keys()
        self.found.update(kept.found)
        for address in given:
            for key in kept.usage["mid"].get(address, ()):
                del self.found[address, key]
        for end, usage in self.at.items():
            self.at[end] = {**kept.usage[end], **usage}
        for address in sorted(given | self.facts.loaded):
            self._settle(address, self.facts.alone[address], self.at, self.found)

    def _unloaded(self, ends: tuple[str, ...]) -> WorkedOut:
        out = WorkedOut({end: {} for end in ends}, {})
        for address, alone in self.facts.alone.items():
            if address not in self.facts.loaded:
                self._settle(address, alone, out.usage, out.found)
        return out

    def _settle(
        self,
        address: str,
        alone: _Alone,
        at: dict[str, UsageMap],
        found: dict[tuple[str, str], Finding],
    ) -> None:
        """Add what the rules of one resource give to ``at`` and ``found``."""
        read = alone.read
        load = tuple(self.load.get(name) for name in read.load)
        given = {end: usage.get(address) for end, usage in at.items()}
        key = (load, *(_read(figures, read.usage) for figures in given.values()))
        findings = read.given.get(key)
        if findings is None:
            findings = read.given[key] = tuple(self._settled(address, alone, given))
        for finding in findings:
            found[address, finding.key] = finding
        for end, usage in at.items():
            if findings:
                usage[address] = {**(given[end] or {}), **{f.key: f.at(end) for f in findings}}

    def _settled(
        self, address: str, alone: _Alone, given: Mapping[str, Mapping[str, Any] | None]
    ) -> Iterator[Finding]:
        """Try the rules in the order of :func:`work_out` until none gives a figure."""
        figures = {end: dict(known or {}) for end, known in given.items()}
        tries = (alone.at_once, *alone.waiting)
        turn = 0
        while turn < len(tries):
            new = list(self._tried(address, tries[turn], figures))
            for finding in new:
                for end, known in figures.items():
                    known[finding.key] = finding.at(end)
            yield from new
            turn = 0 if new else turn + 1

    def add(self, findings: Sequence[Finding]) -> int:
        """Keep what is new among ``findings`` and return how many that is."""
        new = 0
        for finding in findings:
            if _known(self.at["mid"], finding.address, finding.key):
                continue
            new += 1
            self.found[finding.address, finding.key] = finding
            for end, usage in self.at.items():
                usage.setdefault(finding.address, {})[finding.key] = finding.at(end)
            if finding.address in self.facts.rules:
                self.untried.add(finding.address)
            for untried, applied in zip(self.untried_waiting, self.facts.waiting, strict=True):
                if finding.address in applied:
                    untried.add(finding.address)
        return new

    def _findings(self, address: str, rules: _Rules) -> tuple[Finding, ...]:
        """Return what ``rules`` give, worked out once for the same figures and load."""
        load = tuple(self.load.get(name) for name in rules.load)
        # Most resources have no figure yet, at any end.
        key = (load, *(_read(usage.get(address), rules.usage) for usage in self.at.values()))
        found = rules.given.get(key)
        if found is None:
            figures = {end: usage.get(address, {}) for end, usage in self.at.items()}
            found = rules.given[key] = tuple(self._tried(address, rules, figures))
        return found

    def _tried(
        self, address: str, rules: _Rules, given: Mapping[str, Mapping[str, Any]]
    ) -> Iterator[Finding]:
        """Try each rule on its missing figure; the next ones read what it gives."""
        known = {
            end: {k: v for k, v in figures.items() if v is not None and not isinstance(v, Unknown)}
            for end, figures in given.items()
        }
        for rule in rules.rules:
            if rule.usage_key in known["mid"]:
                continue
            values = {end: self._evaluate(address, rule, known[end]) for end in known}
            mid = values["mid"]
            if mid is None:
                continue
            low, high = values.get("low"), values.get("high")
            low, high = (mid if low is None else low), (mid if high is None else high)
            low, high = min(low, high, mid), max(low, high, mid)
            finding = Finding(
                address=address,
                key=rule.usage_key,
                mid=mid,
                low=low * rule.range[0],
                high=high * rule.range[1],
                reason=rule.reason,
                reference=str(rule.reference),
            )
            for end, figures in known.items():
                figures[rule.usage_key] = finding.at(end)
            yield finding

    def _evaluate(
        self, address: str, rule: UsageAssumption, figures: Mapping[str, object]
    ) -> float | None:
        facts = self.facts.facts[address]
        region = facts.region
        activation = {
            "attrs": facts.attrs,
            "region": region if region is not None else Unknown.of("region not known"),
            "usage": figures,
            "month_hours": self.month_hours,
            "stack": self.facts.stack(self.facts.provider[address], self.load),
        }
        try:
            if (
                rule.when is not None
                and cached_expression(rule.when).evaluate(activation) is not True
            ):
                return None
            value = cached_expression(rule.value).evaluate(activation)
        except ExpressionError:
            return None  # it reads something this resource or stack does not have
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        return float(value) if math.isfinite(value) and value >= 0 else None


def _enabled(graph: EstimateGraph, part: str, name: str, region: str | None) -> list[str]:
    """Return the names of the settings of a type that are switched on in a region."""
    return sorted(
        str(plain_value(found.attributes[name]))
        for address, found in graph.resources.items()
        if found.type == part
        and found.mode != "data"
        and graph.region_of(address) == region
        and name in found.attributes
        and "status" in found.attributes
        and plain_value(found.attributes["status"]) == "ENABLED"
    )


def _read(figures: Mapping[str, Any] | None, names: tuple[str, ...]) -> tuple[object, ...]:
    if not figures:
        return ()
    values = (figures.get(name) for name in names)
    return tuple(None if isinstance(value, Unknown) else value for value in values)


def _known(usage: UsageMap, address: str, key: str) -> bool:
    value = usage.get(address, {}).get(key)
    return value is not None and not isinstance(value, Unknown)


_READ: Final[dict[int, tuple[UsageAssumption, dict[str, tuple[str, ...]]]]] = {}


def _references(rule: UsageAssumption) -> dict[str, tuple[str, ...]]:
    """Return the names a rule reads of ``usage`` and ``stack``, sorted."""
    kept = _READ.get(id(rule))
    if kept is not None and kept[0] is rule:
        return kept[1]
    names: dict[str, set[str]] = {"usage": set(), "stack": set()}
    for source in (rule.value, rule.when):
        for path in cached_expression(source).references if source is not None else ():
            root, _, rest = path.partition(".")
            if root in names and rest:
                names[root].add(rest.split(".")[0])
    out = {root: tuple(sorted(found)) for root, found in names.items()}
    _READ[id(rule)] = (rule, out)
    return out


def _waits(rule: UsageAssumption) -> bool:
    return "has(usage." in f"{rule.value} {rule.when or ''}"


def _machines(resource: Resource, facts: ResourceFacts, prices: PriceSource) -> tuple[float, float]:
    """Return how many machines a resource stands for and the vCPUs of each."""
    count = 1.0
    for path in _MACHINES[resource.type]:
        value: object = facts.attrs
        for name in path.split("."):
            if isinstance(value, list):
                value = value[0] if value else None
            value = value.get(name) if isinstance(value, Mapping) else None
        if isinstance(value, str) and NUMBER_TEXT.fullmatch(value):
            value = float(value)
        if isinstance(value, int | float) and not isinstance(value, bool):
            count = float(value)
            break
    named = machine_type_name(resource.provider, facts.attrs)
    spec = machine_spec(prices, resource, facts.attrs, facts.region) if named else None
    size = spec.get("vcpu") if isinstance(spec, dict) else None
    return count, float(size) if size else _USUAL_VCPUS
