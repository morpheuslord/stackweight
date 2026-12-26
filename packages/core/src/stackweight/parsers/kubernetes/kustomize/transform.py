"""The changes a kustomization makes to every object: names, labels, images and replicas.

Each function follows the default field lists of ``kustomize build``
(https://github.com/kubernetes-sigs/kustomize/tree/master/api/internal/konfig/builtinpluginconsts).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import Any, Final

from stackweight.kubernetes.pods import as_list, mapping
from stackweight.parsers.kubernetes.kustomize.data import child
from stackweight.parsers.kubernetes.kustomize.entries import Entry
from stackweight.parsers.kubernetes.objects import CLUSTER_KINDS

__all__ = [
    "add_annotations",
    "add_labels",
    "change_images",
    "change_namespace",
    "change_replicas",
    "fix_references",
    "rename",
]

_KEEP_NAME: Final = frozenset({"Namespace", "CustomResourceDefinition", "APIService"})
_TEMPLATES: Final = {
    **dict.fromkeys(
        ("Deployment", "ReplicaSet", "DaemonSet", "StatefulSet", "ReplicationController", "Job"),
        ("spec", "template"),
    ),
    "Rollout": ("spec", "template"),
    "CronJob": ("spec", "jobTemplate", "spec", "template"),
}
_SELECTED: Final = frozenset({"Deployment", "ReplicaSet", "DaemonSet", "StatefulSet", "Rollout"})
_PLAIN_SELECTOR: Final = frozenset({"Service", "ReplicationController"})
_REPLICATED: Final = frozenset({"Deployment", "ReplicationController", "ReplicaSet", "StatefulSet"})
_IMAGE: Final = re.compile(r"^(?P<name>.+?)(?::(?P<tag>[\w][\w.-]{0,127}))?(?:@(?P<digest>.+))?$")
_MAX_DEPTH: Final = 60


def _at(data: dict[str, Any], path: Iterable[str]) -> dict[str, Any] | None:
    found: Any = data
    for key in path:
        found = found.get(key) if isinstance(found, dict) else None
    return found if isinstance(found, dict) else None


def _template(entry: Entry) -> dict[str, Any] | None:
    path = _TEMPLATES.get(entry.kind)
    return _at(entry.data, path) if path is not None else None


def _texts(pairs: object) -> dict[str, str]:
    return {str(k): str(v) for k, v in pairs.items()} if isinstance(pairs, Mapping) else {}


def _set(holder: dict[str, Any], key: str, pairs: Mapping[str, str]) -> None:
    child(holder, key).update(pairs)


def _label_selectors(data: Any, depth: int = 0) -> Iterator[dict[str, Any]]:  # noqa: ANN401
    """Yield the ``matchLabels`` that a pod's affinity and spread rules already have."""
    if depth > _MAX_DEPTH:
        return
    if isinstance(data, dict):
        rule = data.get("labelSelector")
        if isinstance(rule, dict) and isinstance(rule.get("matchLabels"), dict):
            yield rule["matchLabels"]
        for value in data.values():
            yield from _label_selectors(value, depth + 1)
    elif isinstance(data, list):
        for value in data:
            yield from _label_selectors(value, depth + 1)


def _peers(spec: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Yield the labels by which a network policy names the pods on the other side."""
    for rules, side in ((spec.get("ingress"), "from"), (spec.get("egress"), "to")):
        for rule in rules if isinstance(rules, list) else []:
            for peer in as_list(mapping(rule).get(side)):
                chosen = peer.get("podSelector") if isinstance(peer, dict) else None
                if isinstance(chosen, dict) and isinstance(chosen.get("matchLabels"), dict):
                    yield chosen["matchLabels"]


def add_labels(
    entries: Iterable[Entry], pairs: object, *, selectors: bool = True, templates: bool = True
) -> None:
    """Add labels to every object, and when asked to selectors and pod templates."""
    labels = _texts(pairs)
    if not labels:
        return
    for entry in entries:
        _set(entry.metadata, "labels", labels)
        template = _template(entry)
        if template is not None and (templates or selectors):
            _set(child(template, "metadata"), "labels", labels)
            job = _at(entry.data, ("spec", "jobTemplate"))
            if job is not None:
                _set(child(job, "metadata"), "labels", labels)
        if not selectors:
            continue
        spec = entry.data.get("spec")
        spec = spec if isinstance(spec, dict) else None
        if entry.kind in _PLAIN_SELECTOR:
            if spec is not None:
                _set(spec, "selector", labels)
        elif entry.kind in _SELECTED and spec is not None:
            _set(child(spec, "selector"), "matchLabels", labels)
        elif entry.kind in ("PodDisruptionBudget", "NetworkPolicy") and spec is not None:
            for key in ("selector", "podSelector"):
                found = spec.get(key)
                if isinstance(found, dict) and isinstance(found.get("matchLabels"), dict):
                    found["matchLabels"].update(labels)
            for found in _peers(spec):
                found.update(labels)
        if template is not None:
            for found in _label_selectors(template.get("spec")):
                found.update(labels)
        if entry.kind == "StatefulSet" and spec is not None:
            for claim in as_list(spec.get("volumeClaimTemplates")):
                if isinstance(claim, dict):
                    _set(child(claim, "metadata"), "labels", labels)


def add_annotations(entries: Iterable[Entry], pairs: object) -> None:
    """Add annotations to every object and pod template."""
    notes = _texts(pairs)
    for entry in entries if notes else ():
        _set(entry.metadata, "annotations", notes)
        template = _template(entry)
        if template is not None:
            _set(child(template, "metadata"), "annotations", notes)


def change_namespace(entries: Iterable[Entry], namespace: object) -> None:
    """Move every object that belongs to a namespace, and the subjects of role bindings."""
    if not isinstance(namespace, str) or not namespace:
        return
    for entry in entries:
        entry.remember()
        if entry.kind == "Namespace" and not entry.group:
            entry.metadata["name"] = namespace
        elif entry.kind not in CLUSTER_KINDS:
            entry.metadata["namespace"] = namespace


def rename(entries: Iterable[Entry], prefix: object, suffix: object) -> bool:
    """Put a prefix and suffix on names; return whether any name changed."""
    before = prefix if isinstance(prefix, str) else ""
    after = suffix if isinstance(suffix, str) else ""
    if not before and not after:
        return False
    for entry in entries:
        if entry.kind in _KEEP_NAME or not entry.name:
            continue
        entry.remember()
        key = "name" if entry.metadata.get("name") else "generateName"
        entry.metadata[key] = f"{before}{entry.metadata[key]}{after}"
    return True


def change_replicas(entries: Iterable[Entry], rules: object) -> list[str]:
    """Set replica counts by name; return the names nothing has."""
    lost: list[str] = []
    listed = list(entries)
    for rule in rules if isinstance(rules, list) else []:
        name = rule.get("name") if isinstance(rule, dict) else None
        count = rule.get("count") if isinstance(rule, dict) else None
        if not isinstance(name, str) or isinstance(count, bool) or not isinstance(count, int):
            continue
        found = [
            e for e in listed if e.kind in _REPLICATED and any(n == name for _, n in e.names())
        ]
        for entry in found:
            child(entry.data, "spec")["replicas"] = count
        if not found:
            lost.append(name)
    return lost


def _containers(data: Any, depth: int = 0) -> Iterator[dict[str, Any]]:  # noqa: ANN401
    if depth > _MAX_DEPTH:
        return
    if isinstance(data, dict):
        for key, value in data.items():
            if key in ("containers", "initContainers") and isinstance(value, list):
                yield from (c for c in value if isinstance(c, dict))
            else:
                yield from _containers(value, depth + 1)
    elif isinstance(data, list):
        for value in data:
            yield from _containers(value, depth + 1)


def change_images(entries: Iterable[Entry], rules: object) -> None:
    """Change the name, tag or digest of images."""
    changes = {
        r["name"]: r
        for r in (rules if isinstance(rules, list) else [])
        if isinstance(r, dict) and isinstance(r.get("name"), str)
    }
    if not changes:
        return
    for entry in entries:
        for container in _containers(entry.data.get("spec")):
            image = container.get("image")
            match = _IMAGE.match(image) if isinstance(image, str) and len(image) < 1000 else None
            rule = changes.get(match["name"]) if match is not None else None
            if match is None or rule is None:
                continue
            name = str(rule.get("newName") or match["name"])
            tag, digest = match["tag"], match["digest"]
            if rule.get("digest"):
                tag, digest = None, str(rule["digest"])
            elif rule.get("newTag") is not None:
                tag, digest = str(rule["newTag"]), None
            text = name + (f":{tag}" if tag else "") + (f"@{digest}" if digest else "")
            container["image"] = text


# Names in other objects

type _Names = Mapping[tuple[str, str, str], str]
"""Kind, namespace and an earlier name to the name now."""

_BLOCKS: Final[dict[str, tuple[str, str]]] = {
    "configMap": ("name", "ConfigMap"),
    "configMapRef": ("name", "ConfigMap"),
    "configMapKeyRef": ("name", "ConfigMap"),
    "secretRef": ("name", "Secret"),
    "secretKeyRef": ("name", "Secret"),
    "persistentVolumeClaim": ("claimName", "PersistentVolumeClaim"),
    "defaultBackend": ("serviceName", "Service"),
    "service": ("name", "Service"),
}
_ITEMS: Final[dict[str, tuple[str, str]]] = {
    "imagePullSecrets": ("name", "Secret"),
    "secrets": ("name", "Secret"),
    "tls": ("secretName", "Secret"),
    "backendRefs": ("name", "Service"),
    "parentRefs": ("name", "Gateway"),
}
_FIELDS: Final = {
    "serviceName": "Service",
    "secretName": "Secret",
    "serviceAccountName": "ServiceAccount",
    "storageClassName": "StorageClass",
    "ingressClassName": "IngressClass",
    "gatewayClassName": "GatewayClass",
    "priorityClassName": "PriorityClass",
    "volumeName": "PersistentVolume",
}
_KINDED: Final = frozenset({"scaleTargetRef", "workloadRef", "targetRef", "roleRef"})


def _walk(
    data: Any,  # noqa: ANN401
    change: Callable[[str, object], object],
    depth: int = 0,
) -> None:
    if depth > _MAX_DEPTH:
        return
    if isinstance(data, list):
        for value in data:
            _walk(value, change, depth + 1)
        return
    if not isinstance(data, dict):
        return
    for key, value in data.items():
        if isinstance(value, str):
            if key in _FIELDS:
                data[key] = change(_FIELDS[key], value)
            continue
        if isinstance(value, dict):
            field, kind = _BLOCKS.get(key, ("", ""))
            if key in _KINDED:
                field, kind = "name", str(value.get("kind"))
            if field and field in value:
                value[field] = change(kind, value[field])
        elif isinstance(value, list) and key in _ITEMS:
            field, kind = _ITEMS[key]
            for item in value:
                if isinstance(item, dict) and field in item:
                    item[field] = change(str(item.get("kind") or kind), item[field])
        _walk(value, change, depth + 1)


def fix_references(entries: Iterable[Entry]) -> None:
    """Point every reference at the name its object has now."""
    listed = list(entries)
    now: dict[tuple[str, str, str], str] = {}
    for entry in listed:
        for space, name in entry.past:
            if name != entry.name:
                now.setdefault((entry.kind, space, name), entry.name)
                now.setdefault((entry.kind, entry.namespace, name), entry.name)
    if not now:
        return
    for entry in listed:
        spaces = [entry.namespace, *(s for s, _ in entry.past), ""]

        def change(kind: str, name: object, spaces: list[str] = spaces) -> object:
            if not isinstance(name, str):
                return name
            found = (now.get((kind, space, name)) for space in spaces)
            return next((f for f in found if f is not None), name)

        for key, value in entry.data.items():
            if key != "metadata":
                _walk({key: value}, change)
