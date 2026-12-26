"""Which EC2 machine Karpenter would start for a set of pods.

Karpenter packs the waiting pods onto the smallest type that holds them, then lets EC2 take the
cheapest of that and the next larger ones
(https://karpenter.sh/docs/faq/#how-does-karpenter-dynamically-select-instance-types), so what
runs is close to the type that carries the pods for the least money. That type is worked out
here from the price list: every type the NodePool's requirements allow, tried in order of the
least it could cost.

A real cluster mixes sizes and follows what EC2 has free, so the type is always shown as an
assumption.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from stackweight.kubernetes.nodes import default_max_pods, node_shape
from stackweight.kubernetes.packing import PodGroup, PoolRoom, pack
from stackweight.kubernetes.pods import as_list
from stackweight.kubernetes.pools import is_arm
from stackweight.models.values import Unknown
from stackweight.pricing.source import InstanceSpec, PriceQuery, PriceSource

__all__ = ["Everywhere", "Machine", "cheapest", "machines", "permitted"]

_NAME: Final = re.compile(r"^([a-z]+(?:-[0-9]+tb)?)([0-9]*)([a-z0-9-]*)\.([a-z0-9-]+)$")
_TRIED: Final = 60
"""Types packed in full; Karpenter hands EC2 as many."""
_FILTERS: Final = {
    "productFamily": "Compute Instance",
    "operatingSystem": "Linux",
    "tenancy": "Shared",
    "preInstalledSw": "NA",
    "capacitystatus": "Used",
    "licenseModel": "No License required",
}
"""The price rows of an on-demand Linux instance, as the catalog's cost models ask for them."""
_ACCELERATED: Final = frozenset({"p", "g", "gr", "inf", "trn", "dl", "vt", "f"})
_AWS_LABEL: Final = "karpenter.k8s.aws/"
_AUTO_LABEL: Final = "eks.amazonaws.com/"
_ARCH: Final = "kubernetes.io/arch"


@dataclass(frozen=True, slots=True)
class Machine:
    """An instance type, its size and its on-demand price an hour."""

    name: str
    spec: InstanceSpec
    hourly: float


def machines(prices: PriceSource, region: str) -> list[Machine]:
    """Return the types the price list sells on demand in ``region``, bare metal left out."""
    points = prices.find(
        PriceQuery(
            provider="aws",
            service="AmazonEC2",
            region=region,
            unit="Hrs",
            filters=_FILTERS,
            term="on_demand",
        )
    )
    found: dict[str, Machine] = {}
    for point in points:
        name = point.attributes.get("instanceType", "")
        hourly = float(point.usd_per_unit)
        if hourly <= 0 or ".metal" in name or not _NAME.match(name):
            continue
        spec = prices.instance_spec("aws", name, region)
        if spec is not None and (name not in found or hourly < found[name].hourly):
            found[name] = Machine(name, spec, hourly)
    return [found[n] for n in sorted(found)]


def _labels(machine: Machine) -> dict[str, str | None]:
    """Return the labels Karpenter gives a node of ``machine``; ``None`` for one it lacks."""
    match = _NAME.match(machine.name)
    category, generation, rest, size = match.groups() if match else ("", "", "", "")
    own = {
        "instance-category": category,
        "instance-generation": generation or None,
        "instance-family": machine.name.partition(".")[0],
        "instance-size": size,
        "instance-cpu": str(machine.spec.vcpu),
        "instance-memory": str(round(machine.spec.memory_gib * 1024)),
        "instance-capability-flex": "true" if "flex" in rest else "false",
        "instance-local-nvme": "some" if "d" in rest.partition("-")[0] else None,
        "instance-gpu-count": "some" if category in _ACCELERATED else None,
        "instance-gpu-name": "some" if category in _ACCELERATED else None,
        "instance-gpu-manufacturer": "some" if category in _ACCELERATED else None,
    }
    labels = {f"{prefix}{k}": v for k, v in own.items() for prefix in (_AWS_LABEL, _AUTO_LABEL)}
    return labels | {
        "node.kubernetes.io/instance-type": machine.name,
        "beta.kubernetes.io/instance-type": machine.name,
        _ARCH: "arm64" if is_arm("aws", machine.name) else "amd64",
    }


def _number(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        return math.nan


def _met(rule: Mapping[str, Any], labels: Mapping[str, str | None]) -> bool:
    key, operator = str(rule.get("key")), str(rule.get("operator") or "In")
    if key not in labels:
        return True  # nothing in the price list shows it
    values = [str(v) for v in as_list(rule.get("values"))]
    have = labels[key]
    if operator == "Exists":
        return have is not None
    if operator == "DoesNotExist":
        return have is None
    if operator == "NotIn":
        return have not in values
    if have is None:
        return False
    if have == "some":
        return True  # it has one; the price list does not say which
    if operator == "In":
        return have in values
    limit = _number(values[0]) if values else math.nan
    mine = _number(have)
    return {
        "Gt": mine > limit,
        "Gte": mine >= limit,
        "Lt": mine < limit,
        "Lte": mine <= limit,
    }.get(operator, True)


def permitted(rules: Sequence[Mapping[str, Any]], listed: Iterable[Machine]) -> list[Machine]:
    """Return the machines every requirement allows.

    A NodePool that names no processor type is taken as amd64, because an image built for one
    processor does not run on the other and most are built for amd64 only.
    """
    named = any(rule.get("key") == _ARCH for rule in rules)
    wanted = [*rules, *([] if named else [{"key": _ARCH, "operator": "In", "values": ["amd64"]}])]
    out = []
    for machine in listed:
        labels = _labels(machine)
        if all(_met(rule, labels) for rule in wanted):
            out.append(machine)
    return out


@dataclass(frozen=True, slots=True)
class Everywhere:
    """What the pods on every node ask for."""

    cpu: float
    memory_gib: float
    pods: int


def _room(
    machine: Machine, taken: Everywhere, zones: int, version: str | None, most_pods: int | None
) -> PoolRoom:
    pods = default_max_pods("aws", machine.name, machine.spec.vcpu)
    pods = min(pods, most_pods) if most_pods is not None else pods
    return PoolRoom(
        shape=node_shape("aws", machine.name, machine.spec, pods, version),
        start=0,
        limit=10**6,
        zones=zones,
        taken_cpu=taken.cpu,
        taken_memory_gib=taken.memory_gib,
        taken_pods=taken.pods,
    )


def cheapest(
    choices: Sequence[Machine],
    groups: Sequence[PodGroup],
    taken: Everywhere,
    *,
    zones: int = 1,
    version: str | None = None,
    most_pods: int | None = None,
) -> str | Unknown:
    """Return the type that carries ``groups`` for the least money.

    Args:
        choices: The types to choose from.
        groups: The pods, each allowed on pool 0.
        taken: What runs on every node besides them.
        zones: How many zones the nodes are spread over.
        version: The cluster's Kubernetes version.
        most_pods: Most pods a node takes, when the cluster sets a limit.
    """
    if not choices:
        return Unknown.of("the price list has no machine that its NodePool allows in this region")
    cpu = sum(g.count * g.cpu for g in groups)
    memory = sum(g.count * g.memory_gib for g in groups)
    count = sum(g.count for g in groups)
    floor: list[tuple[float, str, Machine, PoolRoom]] = []
    for machine in choices:
        room = _room(machine, taken, zones, version, most_pods)
        free_cpu, free_memory, free_pods = room.room()
        if free_cpu <= 0 or free_memory <= 0 or free_pods <= 0:
            continue
        if any(g.cpu > free_cpu or g.memory_gib > free_memory for g in groups):
            continue
        nodes = max(1, math.ceil(max(cpu / free_cpu, memory / free_memory, count / free_pods)))
        floor.append((nodes * machine.hourly, machine.name, machine, room))
    if not floor:
        return Unknown.of("no machine that its NodePool allows is large enough for the pods")
    floor.sort(key=lambda f: (f[0], f[1]))
    best, best_cost = floor[0][1], math.inf
    for least, name, machine, room in floor[:_TRIED]:
        if least >= best_cost:
            break
        packed = pack(groups, [room])
        if packed.waiting:
            continue
        cost = max(1, packed.nodes[0]) * machine.hourly
        if cost < best_cost:
            best, best_cost = name, cost
    return best
