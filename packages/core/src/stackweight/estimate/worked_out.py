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
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import islice
from typing import Any, Final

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
"""What rules read of ``stack`` that follows the load; the rest of it is the same at any load."""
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

type Link = Callable[[Mapping[str, UsageMap], set[tuple[str, str]]], list[Finding]]
"""Follows links between resources: takes the usage at each end and the pairs worked out."""


@dataclass(slots=True)
class WorkedOut:
    """The usage at each of :data:`ENDS`, and the figures in it that were worked out."""

    usage: dict[str, UsageMap]
    found: dict[tuple[str, str], Finding]


@dataclass(frozen=True, slots=True)
class Settled:
    """What the rules give that read neither usage nor load, for resources without a figure."""

    usage: dict[str, dict[str, dict[str, float]]]
    found: dict[tuple[str, str], Finding]


class StackFacts:
    """What the rules read of a stack, and which rule applies to which resource.

    It is found once per graph: a sweep works figures out at every point from the same stack.

    Args:
        graph: The stack.
        catalog: The catalog with the rules.
        prices: Gives the size of the machines.
        excluded: Addresses switched off, which nothing counts.
        links: What follows the links between resources, after the rules of each round.
        facts_of: Reads a resource, or returns what was read of it before.
    """

    def __init__(
        self,
        graph: EstimateGraph,
        catalog: Catalog,
        prices: PriceSource,
        excluded: frozenset[str],
        links: Sequence[Link] = (),
        facts_of: Callable[[Resource, EstimateGraph], ResourceFacts] = ResourceFacts,
    ) -> None:
        """Go through the graph's resources."""
        self.links = links
        self.facts: dict[str, ResourceFacts] = {}
        self.provider: dict[str, str] = {}
        self.rules: list[tuple[str, UsageAssumption]] = []
        self.waiting: list[list[tuple[str, UsageAssumption]]] = []
        """Rules that test for a figure, in the order of the file, each with its resources."""
        self.values: dict[tuple[object, ...], float | None] = {}
        self._settled: dict[tuple[str, ...], Settled] = {}
        self.fixed: dict[tuple[str, int, int], Finding | None] = {}
        """What the rules give that read neither usage nor load, which no point changes, by the
        resource, the rule and how many ends were worked out."""
        self._stacks: dict[str, dict[str, Any]] = {}
        self._places: dict[int, dict[str, list[int]]] = {}
        waiting: dict[int, list[tuple[str, UsageAssumption]]] = {}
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
            facts = facts_of(resource, graph)
            if resource.type in _PARTS:
                facts = ResourceFacts(resource, graph)  # one of its own, as it is changed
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
            for rule in rules:
                if _waits(rule):
                    waiting.setdefault(id(rule), []).append((address, rule))
                else:
                    self.rules.append((address, rule))
        self._divide()
        for located in catalog.content.usage_assumptions:
            if (applied := waiting.pop(id(located.item), None)) is not None:
                self.waiting.append(applied)

    def _divide(self) -> None:
        """Take the resources whose rules read neither usage nor load out of ``rules``."""
        read = ((address, _references(rule)) for address, rule in self.rules)
        varying = {a for a, names in read if names["usage"] or not _LOAD.isdisjoint(names["stack"])}
        self.steady: dict[str, list[UsageAssumption]] = {}
        for address, rule in self.rules:
            if address not in varying:
                self.steady.setdefault(address, []).append(rule)
        self.rules = [(address, rule) for address, rule in self.rules if address in varying]

    def settled(self, ends: tuple[str, ...], work: Callable[[], Settled]) -> Settled:
        """Return what the rules in ``steady`` give, worked out once for the same ends."""
        if ends not in self._settled:
            self._settled[ends] = work()
        return self._settled[ends]

    def places(self, rules: Sequence[tuple[str, UsageAssumption]]) -> Mapping[str, list[int]]:
        """Return where the rules of each resource are in one of the lists here."""
        if id(rules) not in self._places:
            found = self._places[id(rules)] = {}
            for index, (address, _) in enumerate(rules):
                found.setdefault(address, []).append(index)
        return self._places[id(rules)]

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
    run.steady()
    # Every round but the last finds a figure, and no figure is found twice.
    while True:
        new = run.rules(facts.rules)
        for link in facts.links:
            new += run.add(link(at, set(run.found)))
        # A rule that tests for a figure waits until nothing else can still give it.
        if not new and not any(run.rules(applied) for applied in facts.waiting):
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
    seen: dict[int, int] = field(default_factory=dict)
    """For each list of rules, how many figures there were when it was last gone through."""

    def steady(self) -> None:
        """Add what follows from the stack alone, which a sweep needs at every point."""
        steady, usage = self.facts.steady, self.at["mid"]
        known = [address for address, figures in usage.items() if figures and address in steady]
        settled = self.facts.settled(tuple(self.at), self._settle)
        self.found.update(settled.found)
        for end, figures in self.at.items():
            given = {address: figures[address] for address in known}
            figures.update({a: dict(worked) for a, worked in settled.usage[end].items()})
            figures.update(given)
        for address in known:
            for rule in steady[address]:
                self.found.pop((address, rule.usage_key), None)
            for rule in steady[address]:
                if not _known(usage, address, rule.usage_key):
                    finding = self._finding(address, rule)
                    self.add([finding] if finding is not None else [])

    def _settle(self) -> Settled:
        """Work out what the rules that read neither usage nor load give without any figure."""
        apart = _Run(self.facts, {end: {} for end in self.at}, self.load, self.month_hours)
        for address, rules in self.facts.steady.items():
            for rule in rules:
                if not _known(apart.at["mid"], address, rule.usage_key):
                    finding = self._finding(address, rule)
                    apart.add([finding] if finding is not None else [])
        usage: dict[str, dict[str, dict[str, float]]] = {
            end: {a: {k: apart.found[a, k].at(end) for k in figures} for a, figures in at.items()}
            for end, at in apart.at.items()
        }
        return Settled(usage, apart.found)

    def rules(self, rules: Sequence[tuple[str, UsageAssumption]]) -> int:
        """Try rules on the figures that are missing; return how many gave one."""
        last = self.seen.get(id(rules))
        self.seen[id(rules)] = len(self.found)
        again: Iterable[tuple[str, UsageAssumption]] = rules
        if last is not None:
            # A rule reads figures of its own resource only: without a new one it gives the same.
            places = self.facts.places(rules)
            changed = {address for address, _ in islice(self.found, last, None)}
            again = [rules[i] for i in sorted(i for a in changed for i in places.get(a, ()))]
        new = 0
        usage = self.at["mid"]
        for address, rule in again:
            if _known(usage, address, rule.usage_key):
                continue
            finding = self._finding(address, rule)
            if finding is not None:
                new += self.add([finding])
        return new

    def _finding(self, address: str, rule: UsageAssumption) -> Finding | None:
        """Return what a rule gives for a resource, or ``None`` when it does not apply."""
        read = _references(rule)
        if read["usage"] or read["stack"]:
            return self._work_out(address, rule)
        key = (address, id(rule), len(self.at))
        if key not in self.facts.fixed:
            self.facts.fixed[key] = self._work_out(address, rule)
        return self.facts.fixed[key]

    def _work_out(self, address: str, rule: UsageAssumption) -> Finding | None:
        values = {end: self._value(address, rule, end) for end in self.at}
        mid = values["mid"]
        if mid is None:
            return None
        low, high = values.get("low"), values.get("high")
        low, high = (mid if low is None else low), (mid if high is None else high)
        low, high = min(low, high, mid), max(low, high, mid)
        return Finding(
            address=address,
            key=rule.usage_key,
            mid=mid,
            low=low * rule.range[0],
            high=high * rule.range[1],
            reason=rule.reason,
            reference=str(rule.reference),
        )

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
        return new

    def _value(self, address: str, rule: UsageAssumption, end: str) -> float | None:
        figures = self.at[end].get(address, _NO_FIGURES)
        read = _references(rule)
        # The same figures give the same result, however often a sweep asks.
        key: tuple[object, ...] = (address, id(rule))
        if read["usage"]:
            seen = [figures.get(k) for k in read["usage"]]
            key += tuple(None if isinstance(v, Unknown) else v for v in seen)
        if read["stack"]:
            key += tuple(self.load.get(k) for k in read["stack"])
        if key not in self.facts.values:
            known = {k: v for k, v in figures.items() if not isinstance(v, Unknown)}
            self.facts.values[key] = self._evaluate(address, rule, known)
        return self.facts.values[key]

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


_NO_FIGURES: Final[Mapping[str, float | Unknown]] = {}


def _known(usage: UsageMap, address: str, key: str) -> bool:
    value = usage.get(address, _NO_FIGURES).get(key)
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
