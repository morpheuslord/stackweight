"""Read Kubernetes objects declared through Terraform into the attributes manifests have.

The ``kubernetes`` provider writes an object as nested blocks in snake case, with a singular
name for each repeated block (``container``, ``env``, ``port``). :func:`from_terraform` turns
that back into the object the API would get and describes it like any manifest. Blocks are
lists here and maps the user writes (labels, limits) are plain maps, so a map's keys are left
as they are. ``kubernetes_manifest`` and ``kubectl_manifest`` hold the object itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from stackweight.catalog.activation import plain_value
from stackweight.kubernetes.describe import CUSTOM, describe_object, is_configuration, resource_type
from stackweight.kubernetes.pods import Facts, mapping
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Source, Unknown

__all__ = ["from_terraform"]

_LISTS: Final = {
    "backend_ref": "backendRefs",
    "container": "containers",
    "container_resource": "containerResource",
    "env": "env",
    "env_from": "envFrom",
    "init_container": "initContainers",
    "limit": "limits",
    "match_expressions": "matchExpressions",
    "match_fields": "matchFields",
    "metric": "metrics",
    "node_selector_term": "nodeSelectorTerms",
    "path": "paths",
    "port": "ports",
    "rule": "rules",
    "sources": "sources",
    "tls": "tls",
    "toleration": "tolerations",
    "topology_spread_constraint": "topologySpreadConstraints",
    "volume": "volumes",
    "volume_claim_template": "volumeClaimTemplates",
    "volume_mount": "volumeMounts",
}
"""Blocks that repeat, and the name of the list they make."""

_SINGLE: Final = frozenset(
    {("port", "service"), ("metric", "pods"), ("metric", "object"), ("metric", "external")}
)
"""Blocks of those names that are one object inside these parents."""

_REQUIRED: Final = "required_during_scheduling_ignored_during_execution"
_RENAMED: Final = {"storage_provisioner": "provisioner", "cluster_ip": "clusterIP"}
_HOLDERS: Final = frozenset({"kubernetes_manifest", "kubectl_manifest"})
_REPLACED: Final = frozenset({"metadata", "spec", "data", "manifest", "yaml_body", "binary_data"})
_MAX_DEPTH: Final = 40


def _camel(name: str) -> str:
    first, *rest = name.split("_")
    return first + "".join(part.capitalize() for part in rest)


def _object(block: Mapping[str, Any], parent: str, depth: int) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in block.items():
        if value is None:
            continue
        name = _RENAMED.get(key, _camel(key))
        if not isinstance(value, list) or not value or not isinstance(value[0], Mapping):
            out[name] = value
            continue
        if depth >= _MAX_DEPTH:
            continue
        items = [_object(v, key, depth + 1) for v in value if isinstance(v, Mapping)]
        if key == _REQUIRED and parent in ("pod_affinity", "pod_anti_affinity"):
            out[name] = items
        elif key in _LISTS and (key, parent) not in _SINGLE:
            out[_LISTS[key]] = items
        elif key == "policy" and parent in ("scale_up", "scale_down"):
            out["policies"] = items
        else:
            out[name] = items[0]
    return out


def _manifest(resource: Resource) -> dict[str, Any] | Unknown | None:
    """Return the object a ``kubernetes_manifest`` holds."""
    held = resource.attributes.get("manifest") or resource.attributes.get("yaml_body")
    if held is None:
        return None
    value = plain_value(held)
    if isinstance(value, str):
        from stackweight.parsers.kubernetes.documents import read_documents

        documents = read_documents(value)
        value = documents[0].data if documents else None
    if isinstance(value, Unknown):
        return value
    return dict(value) if isinstance(value, Mapping) else None


def _attributes(
    resource: Resource, name: object, space: object, facts: Facts
) -> dict[str, AttrValue]:
    out = {k: v for k, v in resource.attributes.items() if k not in _REPLACED}
    origin = resource.source_ref

    def made(value: JSONValue | Unknown) -> AttrValue:
        if isinstance(value, Unknown):
            return AttrValue.unknown(value.reason_text(), origin)
        return AttrValue(value=value, source=Source.CODE, origin=origin)

    out["name"] = made(name if isinstance(name, str | Unknown) else resource.name)
    out["namespace"] = made(space if isinstance(space, str | Unknown) and space else "default")
    for key, value in facts.items():
        if key != "replicas_by_default":
            out[key] = made(value)
    return out


def from_terraform(resource: Resource) -> Resource | None:
    """Return ``resource`` with a manifest's attributes, or ``None`` when it has them already."""
    if resource.mode != "managed" or "namespace" in resource.attributes:
        return None
    type_ = resource.type
    if type_ in _HOLDERS:
        held = _manifest(resource)
        if held is None or isinstance(held, Unknown):
            return None
        group, _, _ = str(held.get("apiVersion") or "").rpartition("/")
        kind = str(held.get("kind") or "")
        type_ = resource_type(group, kind)
        if type_ == CUSTOM and is_configuration(group, kind):
            return None
        data = held
    elif type_.startswith("kubernetes_") and "metadata" in resource.attributes:
        block = {k: plain_value(v) for k, v in resource.attributes.items() if "." not in k}
        data = _object(block, "", 0)
        spec = mapping(data.get("spec"))
        source = mapping(spec.get("persistentVolumeSource"))
        if source:
            data["spec"] = {**spec, **source}
        if type_ == "kubernetes_secret":
            data.pop("data", None)
    else:
        return None
    metadata = mapping(data.get("metadata"))
    facts = describe_object(type_, data)
    if type_ == CUSTOM:
        facts = {"kind": str(data.get("kind")), "api_group": str(data.get("apiVersion"))}
    attributes = _attributes(resource, metadata.get("name"), metadata.get("namespace"), facts)
    return resource.model_copy(update={"type": type_, "attributes": attributes})
