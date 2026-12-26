"""How objects that send requests on say where: routes, virtual services, splits, rollouts.

Every kind writes its conditions in its own way. Here they get one: ``{"path": [kind, text],
"method", "headers", "query", "hosts"}`` for a match, and ``{"service", "namespace", "weight",
"subset"}`` for a target. :mod:`stackweight.load.balancers.kubernetes` follows them.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from stackweight.kubernetes.pods import Facts, mapping, mappings, text_map
from stackweight.kubernetes.quantities import seconds
from stackweight.models.values import JSONValue

__all__ = [
    "describe_destination",
    "describe_flagger",
    "describe_split",
    "describe_virtual_service",
    "rollout_strategy",
    "route_rules",
]

_KINDS: Final = {
    "Exact": "exact",
    "PathPrefix": "segments",
    "RegularExpression": "regex",
    "exact": "exact",
    "prefix": "prefix",
    "regex": "regex",
}


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _pair(value: object, kind: str) -> list[JSONValue]:
    return [_KINDS.get(kind, "exact"), str(value)]


def _target(block: Mapping[str, Any]) -> dict[str, JSONValue] | None:
    if block.get("kind", "Service") != "Service" or not isinstance(block.get("name"), str):
        return None
    out: dict[str, JSONValue] = {"service": block["name"]}
    if isinstance(block.get("namespace"), str):
        out["namespace"] = block["namespace"]
    weight = _number(block.get("weight"))
    if weight is not None:
        out["weight"] = weight
    return out


def _gateway_match(block: Mapping[str, Any]) -> dict[str, JSONValue]:
    out: dict[str, JSONValue] = {}
    path = mapping(block.get("path"))
    if path:
        out["path"] = _pair(path.get("value", "/"), str(path.get("type") or "PathPrefix"))
    method = block.get("method")
    if isinstance(method, str):
        out["method"] = method
    elif isinstance(method, Mapping):  # of a GRPCRoute: a service and a method
        named = "/".join(str(method.get(k) or "") for k in ("service", "method")).rstrip("/")
        out["path"] = ["exact" if method.get("method") else "segments", f"/{named}"]
    for name, key in (("headers", "headers"), ("query", "queryParams")):
        pairs: list[JSONValue] = [
            [str(h.get("name")), *_pair(h.get("value"), str(h.get("type") or "Exact"))]
            for h in mappings(block.get(key))
        ]
        if pairs:
            out[name] = pairs
    return out


def _mirrored(block: Mapping[str, Any]) -> dict[str, JSONValue] | None:
    copy = mapping(block.get("requestMirror"))
    target = _target(mapping(copy.get("backendRef")))
    if target is None:
        return None
    fraction = mapping(copy.get("fraction"))
    percent = _number(copy.get("percent"))
    if fraction:
        whole = _number(fraction.get("denominator")) or 100.0
        percent = 100 * (_number(fraction.get("numerator")) or 0.0) / whole
    return {**target, "percent": 100.0 if percent is None else percent}


def route_rules(spec: Mapping[str, Any]) -> Facts:
    """Return the hosts and rules of an HTTPRoute, a GRPCRoute or one of their kin."""
    rules: list[JSONValue] = []
    for block in mappings(spec.get("rules")):
        filters = mappings(block.get("filters"))
        rule: dict[str, JSONValue] = {
            "matches": [dict(_gateway_match(m)) for m in mappings(block.get("matches"))],
            "targets": [t for b in mappings(block.get("backendRefs")) if (t := _target(b))],
        }
        mirrors: list[JSONValue] = [m for f in filters if (m := _mirrored(f)) is not None]
        if mirrors:
            rule["mirrors"] = mirrors
        if any(f.get("type") == "RequestRedirect" for f in filters):
            rule["answers"] = "a redirect"
        rules.append(rule)
    out: Facts = {"routes": rules}
    hosts: list[JSONValue] = [h for h in spec.get("hostnames") or [] if isinstance(h, str)]
    if hosts:
        out["hosts"] = hosts
    return out


def _istio_text(block: object) -> list[JSONValue] | None:
    for kind in ("exact", "prefix", "regex"):
        value = mapping(block).get(kind)
        if isinstance(value, str):
            return _pair(value, kind)
    return None


def _istio_match(block: Mapping[str, Any]) -> dict[str, JSONValue]:
    out: dict[str, JSONValue] = {}
    if (path := _istio_text(block.get("uri"))) is not None:
        out["path"] = path
    if (method := _istio_text(block.get("method"))) is not None:
        out["method"] = method[1] if method[0] == "exact" else "*"
    if (host := _istio_text(block.get("authority"))) is not None:
        out["host"] = host
    for name, key in (("headers", "headers"), ("query", "queryParams")):
        pairs: list[JSONValue] = [
            [str(header), *(_istio_text(value) or ["any", ""])]
            for header, value in mapping(block.get(key)).items()
        ]
        if pairs:
            out[name] = pairs
    return out


def _destination(block: Mapping[str, Any]) -> dict[str, JSONValue]:
    where = mapping(block.get("destination")) or block
    out: dict[str, JSONValue] = {"service": str(where.get("host") or "")}
    if isinstance(where.get("subset"), str):
        out["subset"] = where["subset"]
    weight = _number(block.get("weight"))
    if weight is not None:
        out["weight"] = weight
    return out


def describe_virtual_service(data: Mapping[str, Any]) -> Facts:
    """Istio: the hosts it is for, and its rules in order."""
    spec = mapping(data.get("spec"))
    rules: list[JSONValue] = []
    for block in mappings(spec.get("http")):
        rule: dict[str, JSONValue] = {
            "matches": [dict(_istio_match(m)) for m in mappings(block.get("match"))],
            "targets": [dict(_destination(r)) for r in mappings(block.get("route"))],
        }
        percent = _number(mapping(block.get("mirrorPercentage")).get("value"))
        old = _number(block.get("mirrorPercent", block.get("mirror_percent")))
        whole = next((p for p in (percent, old) if p is not None), 100.0)
        mirrors: list[JSONValue] = []
        if mapping(block.get("mirror")):
            mirrors.append({**_destination(mapping(block.get("mirror"))), "percent": whole})
        for copy in mappings(block.get("mirrors")):
            each = _number(mapping(copy.get("percentage")).get("value"))
            mirrors.append({**_destination(copy), "percent": 100.0 if each is None else each})
        if mirrors:
            rule["mirrors"] = mirrors
        if mapping(block.get("redirect")):
            rule["answers"] = "a redirect"
        elif mapping(block.get("directResponse")):
            rule["answers"] = "an answer of its own"
        rules.append(rule)
    out: Facts = {"routes": rules}
    hosts: list[JSONValue] = [h for h in spec.get("hosts") or [] if isinstance(h, str)]
    gateways: list[JSONValue] = [g for g in spec.get("gateways") or [] if isinstance(g, str)]
    out["hosts"], out["gateways"] = hosts, gateways
    if spec.get("tcp") or spec.get("tls"):
        out["other_protocols"] = True
    return out


def describe_destination(data: Mapping[str, Any]) -> Facts:
    """Istio: the subsets of a service's pods, by their labels, and how a pod is picked."""
    spec = mapping(data.get("spec"))
    subsets: dict[str, JSONValue] = {
        str(s.get("name")): dict(text_map(s.get("labels"))) for s in mappings(spec.get("subsets"))
    }
    out: Facts = {"host": str(spec.get("host") or ""), "subsets": subsets}
    picks = mapping(mapping(spec.get("trafficPolicy")).get("loadBalancer"))
    by_key = mapping(picks.get("consistentHash"))
    if by_key:
        out["algorithm"] = "CONSISTENT_HASH"
        held = seconds(mapping(by_key.get("httpCookie")).get("ttl"))
        if held:
            out["cookie_ttl_s"] = held
    elif isinstance(picks.get("simple"), str):
        out["algorithm"] = picks["simple"]
    slow = seconds(mapping(picks.get("warmup")).get("duration", picks.get("warmupDurationSecs")))
    if slow:
        out["slow_start_s"] = slow
    return out


def describe_split(data: Mapping[str, Any]) -> Facts:
    """SMI and Linkerd: the services that stand in for one, by weight."""
    spec = mapping(data.get("spec"))
    targets: list[JSONValue] = []
    for backend in mappings(spec.get("backends")):
        weight = _number(backend.get("weight"))
        targets.append(
            {
                "service": str(backend.get("service") or ""),
                "weight": 0.0 if weight is None else weight,
            }
        )
    return {"service": str(spec.get("service") or ""), "targets": targets}


def describe_flagger(data: Mapping[str, Any]) -> Facts:
    """Flagger: the workload it releases and the steps its new version gets requests in."""
    spec = mapping(data.get("spec"))
    analysis = mapping(spec.get("analysis")) or mapping(spec.get("canaryAnalysis"))
    target = mapping(spec.get("targetRef"))
    steps: list[JSONValue] = [
        w for value in analysis.get("stepWeights") or [] if (w := _number(value)) is not None
    ]
    most, each = _number(analysis.get("maxWeight")), _number(analysis.get("stepWeight"))
    if not steps and most and each:
        steps = [each * (n + 1) for n in range(min(int(most / each), 100))]
    return {
        "target": str(target.get("name") or ""),
        "target_kind": str(target.get("kind") or "Deployment"),
        "release_steps": steps,
    }


def rollout_strategy(spec: Mapping[str, Any]) -> Facts:
    """Argo Rollouts: the shares its new version gets while a release goes on."""
    canary = mapping(mapping(spec.get("strategy")).get("canary"))
    steps: list[JSONValue] = [
        w for s in mappings(canary.get("steps")) if (w := _number(s.get("setWeight"))) is not None
    ]
    return {"release_steps": steps} if steps else {}
