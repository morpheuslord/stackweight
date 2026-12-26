"""What a pod asks for and where it may run, read from its spec.

The effective request follows the scheduler
(https://kubernetes.io/docs/concepts/workloads/pods/init-containers/#resource-sharing-within-containers):
the sum over the containers and the sidecars, or the largest init container with the
sidecars started before it when that is more, plus the runtime class's overhead. A container
with a limit and no request asks for its limit.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from stackweight.kubernetes.hosts import hosts_in
from stackweight.kubernetes.quantities import cores, gibibytes, parse_quantity
from stackweight.models.values import JSONValue, Unknown

__all__ = [
    "ContainerDefaults",
    "Facts",
    "as_list",
    "describe_pod",
    "mapping",
    "mappings",
    "text_map",
]

type Facts = dict[str, JSONValue | Unknown]
"""Attribute name to value; an unknown one says why."""

_GPUS: Final = ("nvidia.com/gpu", "amd.com/gpu", "gpu.intel.com/i915", "aws.amazon.com/neuron")
_HOSTNAME: Final = "kubernetes.io/hostname"
_ZONES: Final = ("topology.kubernetes.io/zone", "failure-domain.beta.kubernetes.io/zone")
MAX_CONTAINERS: Final = 100
"""Most containers of one pod kept in its attributes."""


@dataclass(frozen=True, slots=True)
class ContainerDefaults:
    """What a namespace's LimitRange gives a container that leaves an amount out."""

    cpu_request: float | None = None
    memory_request: float | None = None
    cpu_limit: float | None = None
    memory_limit: float | None = None


@dataclass(slots=True)
class _Amount:
    """A sum that becomes unknown when any part is, and remembers parts that were left out."""

    total: float = 0.0
    unknown: Unknown | None = None
    missing: list[str] = field(default_factory=list)

    def add(self, value: float | Unknown | None, name: str) -> None:
        if isinstance(value, Unknown):
            self.unknown = value if self.unknown is None else self.unknown.merge(value)
        elif value is None:
            self.missing.append(name)
        else:
            self.total += value


def mapping(value: object) -> Mapping[str, Any]:
    """Return ``value`` when it is a mapping, else an empty one."""
    return value if isinstance(value, Mapping) else {}


def mappings(value: object) -> list[Mapping[str, Any]]:
    """Return the mappings in a list; empty for anything else."""
    return [v for v in value if isinstance(v, Mapping)] if isinstance(value, list) else []


def as_list(value: object) -> list[Any]:
    """Return ``value`` when it is a list, else an empty one: a file may hold anything there."""
    return value if isinstance(value, list) else []


def text_map(value: object) -> dict[str, JSONValue]:
    """Return a map of labels as text to text, without the values that are not known."""
    return {
        str(k): v if isinstance(v, str) else _as_text(v)
        for k, v in mapping(value).items()
        if not isinstance(v, Unknown | list | dict) and v is not None
    }


def _as_text(value: object) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


def _amount(value: object, kind: str) -> float | Unknown | None:
    if value is None or isinstance(value, Unknown):
        return value
    number = cores(value) if kind == "cpu" else gibibytes(value)
    if number is None:
        return Unknown.of(f"{value!r} is not a {kind} quantity"[:200])
    return number


@dataclass(frozen=True, slots=True)
class _Needs:
    """One container's requests and limits, defaults applied."""

    name: str
    cpu: float | Unknown | None
    memory: float | Unknown | None
    cpu_limit: float | Unknown | None
    memory_limit: float | Unknown | None
    gpu: float


type _Part = float | Unknown | None
"""An amount, one that is not known, or one that is not set."""


def _first(*values: _Part) -> _Part:
    return next((v for v in values if v is not None), None)


def _needs(container: Mapping[str, Any], defaults: ContainerDefaults) -> _Needs:
    resources = mapping(container.get("resources"))
    asked, limits = mapping(resources.get("requests")), mapping(resources.get("limits"))
    cpu_limit = _amount(limits.get("cpu"), "cpu")
    memory_limit = _amount(limits.get("memory"), "memory")
    gpu = sum(parse_quantity(limits.get(g) or asked.get(g)) or 0.0 for g in _GPUS)
    return _Needs(
        name=str(container.get("name") or "container"),
        # A limit written on the container counts before the namespace's default request.
        cpu=_first(_amount(asked.get("cpu"), "cpu"), cpu_limit, defaults.cpu_request),
        memory=_first(
            _amount(asked.get("memory"), "memory"), memory_limit, defaults.memory_request
        ),
        cpu_limit=_first(cpu_limit, defaults.cpu_limit),
        memory_limit=_first(memory_limit, defaults.memory_limit),
        gpu=gpu,
    )


def _effective(
    running: Sequence[float | Unknown | None],
    names: Sequence[str],
    peaks: Iterable[float | Unknown | None],
    overhead: float,
) -> tuple[float | Unknown, list[str]]:
    total = _Amount(total=overhead)
    for value, name in zip(running, names, strict=True):
        total.add(value, name)
    if total.unknown is not None:
        return total.unknown, total.missing
    best = total.total
    for peak in peaks:
        if isinstance(peak, Unknown):
            return peak, total.missing
        best = max(best, (peak or 0.0) + overhead)
    return round(best, 9), total.missing


def _init_peaks(inits: list[tuple[_Needs, bool]], attribute: str) -> list[float | Unknown | None]:
    """What each plain init container needs together with the sidecars started before it."""
    sidecars = 0.0
    out: list[float | Unknown | None] = []
    for needs, sidecar in inits:
        value: float | Unknown | None = getattr(needs, attribute)
        if isinstance(value, Unknown):
            out.append(value)
        elif sidecar:
            sidecars += value or 0.0
        else:
            out.append(sidecars + (value or 0.0))
    return out


def _limit(running: Sequence[_Needs], attribute: str) -> float | Unknown | None:
    """Return the pod's limit; ``None`` when a container has none and may use the node's all."""
    total = _Amount()
    for needs in running:
        total.add(getattr(needs, attribute), needs.name)
    if total.unknown is not None:
        return total.unknown
    return None if total.missing or not running else round(total.total, 9)


def describe_pod(
    spec: Mapping[str, Any],
    labels: Mapping[str, JSONValue],
    defaults: ContainerDefaults | None = None,
) -> Facts:
    """Return the attributes that sizing, placing and linking a pod read.

    Args:
        spec: The pod's ``spec``, as the API writes it.
        labels: The pod's labels, for its rules about pods like itself.
        defaults: The namespace's LimitRange defaults.
    """
    defaults = defaults or ContainerDefaults()
    main = mappings(spec.get("containers"))
    initial = mappings(spec.get("initContainers"))
    inits = [(_needs(c, defaults), c.get("restartPolicy") == "Always") for c in initial]
    running = [n for n, sidecar in inits if sidecar] + [_needs(c, defaults) for c in main]
    names = [n.name for n in running]
    overhead = mapping(spec.get("overhead"))
    cpu, no_cpu = _effective(
        [n.cpu for n in running],
        names,
        _init_peaks(inits, "cpu"),
        cores(overhead.get("cpu")) or 0.0,
    )
    memory, no_memory = _effective(
        [n.memory for n in running],
        names,
        _init_peaks(inits, "memory"),
        gibibytes(overhead.get("memory")) or 0.0,
    )
    cpu_limit, memory_limit = _limit(running, "cpu_limit"), _limit(running, "memory_limit")
    whole = mapping(spec.get("resources"))  # requests written for the pod as a whole
    asked, capped = mapping(whole.get("requests")), mapping(whole.get("limits"))
    if (found := _amount(asked.get("cpu"), "cpu")) is not None:
        cpu, no_cpu = found, []
    if (found := _amount(asked.get("memory"), "memory")) is not None:
        memory, no_memory = found, []
    out: Facts = {
        "containers": [_container(c, n) for c, n in _pairs(main, defaults)][:MAX_CONTAINERS],
        "pod_cpu_request": cpu,
        "pod_memory_request_gib": memory,
    }
    limits = {
        "pod_cpu_limit": _first(_amount(capped.get("cpu"), "cpu"), cpu_limit),
        "pod_memory_limit_gib": _first(_amount(capped.get("memory"), "memory"), memory_limit),
    }
    out.update({k: v for k, v in limits.items() if v is not None})
    gpus = sum(n.gpu for n in running)
    if gpus:
        out["pod_gpu"] = gpus
    if no_cpu:
        out["no_cpu_request"] = list(no_cpu)
    if no_memory:
        out["no_memory_request"] = list(no_memory)
    out.update(_placing(spec, labels))
    out.update(_uses(spec, [*initial, *main]))
    out.update(_serving(spec, main))
    return out


def _pairs(
    containers: Iterable[Mapping[str, Any]], defaults: ContainerDefaults
) -> Iterator[tuple[Mapping[str, Any], _Needs]]:
    for container in containers:
        yield container, _needs(container, defaults)


def _known(value: float | Unknown | None) -> float | None:
    return None if isinstance(value, Unknown) else value


def _container(container: Mapping[str, Any], needs: _Needs) -> JSONValue:
    out: dict[str, JSONValue] = {"name": needs.name}
    image = container.get("image")
    if isinstance(image, str):
        out["image"] = image
    for key, value in (
        ("cpu_request", needs.cpu),
        ("memory_request_gib", needs.memory),
        ("cpu_limit", needs.cpu_limit),
        ("memory_limit_gib", needs.memory_limit),
    ):
        known = _known(value)
        if known is not None:
            out[key] = known
    ports: list[JSONValue] = [
        p["containerPort"]
        for p in mappings(container.get("ports"))
        if isinstance(p.get("containerPort"), int)
    ]
    if ports:
        out["ports"] = ports
    return out


def _whole(value: object, default: int) -> int:
    """Return a whole number, or ``default`` for anything else."""
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _serving(spec: Mapping[str, Any], main: Sequence[Mapping[str, Any]]) -> Facts:
    """Return when a pod starts and stops to get requests: its readiness probe and its end."""
    out: Facts = {}
    slowest: dict[str, JSONValue] | None = None
    for container in main:
        probe = mapping(container.get("readinessProbe"))
        if not probe:
            continue
        found: dict[str, JSONValue] = {
            "period": max(_whole(probe.get("periodSeconds"), 10), 1),
            "failures": max(_whole(probe.get("failureThreshold"), 3), 1),
            "successes": max(_whole(probe.get("successThreshold"), 1), 1),
            "timeout": max(_whole(probe.get("timeoutSeconds"), 1), 1),
            "delay": _whole(probe.get("initialDelaySeconds"), 0),
        }
        # The pod is out of its Services once one container isn't ready, whichever it is.
        first = _whole(found["period"], 10) * _whole(found["failures"], 3)
        if slowest is None or first < _whole(slowest["period"], 10) * _whole(
            slowest["failures"], 3
        ):
            slowest = found
    if slowest is not None:
        out["readiness"] = slowest
    # A pod isn't ready before its probes may ask, and those of readiness wait for the start's.
    waits = [
        _whole(mapping(c.get("startupProbe")).get("initialDelaySeconds"), 0)
        + _whole(mapping(c.get("readinessProbe")).get("initialDelaySeconds"), 0)
        for c in main
    ]
    if max(waits, default=0) > 0:
        out["ready_no_sooner_s"] = max(waits)
    if isinstance(spec.get("priorityClassName"), str):
        out["priority_class"] = spec["priorityClassName"]
    if "terminationGracePeriodSeconds" in spec:
        out["grace_period_s"] = _whole(spec.get("terminationGracePeriodSeconds"), 30)
    return out


def _placing(spec: Mapping[str, Any], labels: Mapping[str, JSONValue]) -> Facts:
    """Return the rules on which nodes and zones may take the pod."""
    out: Facts = {}
    selector = text_map(spec.get("nodeSelector"))
    if selector:
        out["node_selector"] = selector
    affinity = mapping(spec.get("affinity"))
    required = mapping(affinity.get("nodeAffinity")).get(
        "requiredDuringSchedulingIgnoredDuringExecution"
    )
    terms: list[JSONValue] = []
    for term in mappings(mapping(required).get("nodeSelectorTerms")):
        rules: list[JSONValue] = [
            {
                "key": str(e.get("key")),
                "operator": str(e.get("operator") or "In"),
                "values": [str(v) for v in as_list(e.get("values")) if not isinstance(v, Unknown)],
            }
            for e in mappings(term.get("matchExpressions"))
        ]
        if rules:
            terms.append(rules)
    if terms:
        out["required_nodes"] = terms
    tolerations: list[JSONValue] = [
        {
            k: str(t[k])
            for k in ("key", "operator", "value", "effect")
            if t.get(k) is not None and not isinstance(t[k], Unknown)
        }
        for t in mappings(spec.get("tolerations"))
    ]
    if tolerations:
        out["tolerations"] = tolerations
    apart = mapping(affinity.get("podAntiAffinity")).get(
        "requiredDuringSchedulingIgnoredDuringExecution"
    )
    topologies = {
        str(rule.get("topologyKey"))
        for rule in mappings(apart)
        if _selects(rule.get("labelSelector"), labels)
    }
    # On the node's own network every port of a container is a port of the node.
    on_node = spec.get("hostNetwork") is True
    ports = any(
        p.get("hostPort") or (on_node and p.get("containerPort"))
        for c in mappings(spec.get("containers"))
        for p in mappings(c.get("ports"))
    )
    if _HOSTNAME in topologies or ports:
        out["one_per_node"] = True
    if topologies & set(_ZONES):
        out["one_per_zone"] = True
    for rule in mappings(spec.get("topologySpreadConstraints")):
        if str(rule.get("whenUnsatisfiable") or "DoNotSchedule") != "DoNotSchedule":
            continue
        skew = rule.get("maxSkew")
        allowed = skew if isinstance(skew, int) and not isinstance(skew, bool) and skew > 0 else 1
        if rule.get("topologyKey") in _ZONES:
            out["zone_skew"] = allowed
        elif rule.get("topologyKey") == _HOSTNAME:
            out["node_skew"] = allowed
    if isinstance(spec.get("runtimeClassName"), str):
        out["runtime_class"] = spec["runtimeClassName"]
    return out


def _selects(selector: object, labels: Mapping[str, JSONValue]) -> bool:
    """Whether a label selector picks a pod with ``labels``."""
    chosen = mapping(selector)
    if not chosen:
        return False
    for key, value in mapping(chosen.get("matchLabels")).items():
        if labels.get(str(key)) != value:
            return False
    for rule in mappings(chosen.get("matchExpressions")):
        have, values = labels.get(str(rule.get("key"))), as_list(rule.get("values"))
        operator = rule.get("operator")
        wanted = {
            "In": have in values,
            "NotIn": have not in values,
            "Exists": have is not None,
            "DoesNotExist": have is None,
        }.get(str(operator), False)
        if not wanted:
            return False
    return True


def _uses(spec: Mapping[str, Any], containers: Iterable[Mapping[str, Any]]) -> Facts:
    """Return the volumes, ConfigMaps, Secrets and hosts the pod uses, by name."""
    claims: dict[str, None] = {}
    configs: dict[str, None] = {}
    secrets: dict[str, None] = {}
    templates: list[JSONValue] = []

    def note(into: dict[str, None], value: object) -> None:
        if isinstance(value, str) and value:
            into[value] = None

    for volume in mappings(spec.get("volumes")):
        note(claims, mapping(volume.get("persistentVolumeClaim")).get("claimName"))
        note(configs, mapping(volume.get("configMap")).get("name"))
        note(secrets, mapping(volume.get("secret")).get("secretName"))
        for source in mappings(mapping(volume.get("projected")).get("sources")):
            note(configs, mapping(source.get("configMap")).get("name"))
            note(secrets, mapping(source.get("secret")).get("name"))
        template = mapping(mapping(volume.get("ephemeral")).get("volumeClaimTemplate"))
        if template:
            templates.append(describe_claim(template, str(volume.get("name") or "volume")))
    settings: list[tuple[str, str]] = []
    for container in containers:
        for source in mappings(container.get("envFrom")):
            note(configs, mapping(source.get("configMapRef")).get("name"))
            note(secrets, mapping(source.get("secretRef")).get("name"))
        for item in mappings(container.get("env")):
            origin = mapping(item.get("valueFrom"))
            note(configs, mapping(origin.get("configMapKeyRef")).get("name"))
            note(secrets, mapping(origin.get("secretKeyRef")).get("name"))
            if isinstance(item.get("value"), str):
                settings.append((str(item.get("name") or "env"), item["value"]))
        for key in ("command", "args"):
            for text in as_list(container.get(key)):
                if isinstance(text, str):
                    name, equals, value = text.partition("=")
                    settings.append((name.lstrip("-") or key, value) if equals else (key, text))
    out: Facts = {}
    for name, found in (("claims", claims), ("config_maps", configs), ("secrets", secrets)):
        if found:
            out[name] = list(found)
    if templates:
        out["ephemeral_volumes"] = templates
    hosts = hosts_in(settings)
    if hosts:
        out["connections"] = list(hosts)
    account = spec.get("serviceAccountName") or spec.get("serviceAccount")
    if isinstance(account, str):
        out["service_account"] = account
    return out


def describe_claim(claim: Mapping[str, Any], fallback: str) -> dict[str, JSONValue]:
    """Return the name, size, class and access modes of a volume claim or its template.

    ``size_gib`` is ``None`` when the size is not known.
    """
    spec = mapping(claim.get("spec"))
    asked = mapping(mapping(spec.get("resources")).get("requests")).get("storage")
    size = _amount(asked, "storage")
    name = mapping(claim.get("metadata")).get("name")
    out: dict[str, JSONValue] = {
        "name": name if isinstance(name, str) else fallback,
        "size_gib": _known(size),
    }
    if isinstance(spec.get("storageClassName"), str):
        out["storage_class"] = spec["storageClassName"]
    modes = [m for m in as_list(spec.get("accessModes")) if isinstance(m, str)]
    if modes:
        out["access_modes"] = list(modes)
    return out
