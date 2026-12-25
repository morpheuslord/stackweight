"""Kubernetes objects as they are declared, whatever form declared them."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Final

from stackweight.models.parsed_stack import StackWarning
from stackweight.models.values import Origin
from stackweight.parsers.kubernetes.documents import read_documents
from stackweight.yamlsafe import MarkedDict

__all__ = ["CLUSTER_KINDS", "MAX_OBJECTS", "KubeObject", "ObjectSet", "objects_in"]

_INSTALLER: Final = "kubeadm.k8s.io"
"""The API group of the cluster installer's own files."""

MAX_OBJECTS: Final = 50_000
"""Most objects read from one stack."""

CLUSTER_KINDS: Final = frozenset(
    {
        "APIService",
        "CSIDriver",
        "ClusterIssuer",
        "ClusterRole",
        "ClusterRoleBinding",
        "ClusterSecretStore",
        "CustomResourceDefinition",
        "EC2NodeClass",
        "GatewayClass",
        "IngressClass",
        "MutatingWebhookConfiguration",
        "Namespace",
        "NodePool",
        "PersistentVolume",
        "PriorityClass",
        "RuntimeClass",
        "StorageClass",
        "ValidatingAdmissionPolicy",
        "ValidatingAdmissionPolicyBinding",
        "ValidatingWebhookConfiguration",
        "VolumeSnapshotClass",
    }
)
"""Kinds that belong to the cluster and not to a namespace."""


@dataclass(frozen=True, slots=True)
class KubeObject:
    """One object of a manifest.

    Attributes:
        group: The API group (``apps``), empty for the core group.
        version: The API version (``v1``).
        kind: The kind (``Deployment``).
        name: ``metadata.name``.
        namespace: The namespace, ``default`` when the object names none, empty for a kind
            that belongs to the cluster.
        data: The whole object.
        origin: The file and line it starts on.
    """

    group: str
    version: str
    kind: str
    name: str
    namespace: str
    data: dict[str, Any]
    origin: Origin

    @property
    def key(self) -> tuple[str, str, str, str]:
        """What makes the object the same object: group, kind, namespace and name."""
        return self.group, self.kind, self.namespace, self.name

    @property
    def metadata(self) -> dict[str, Any]:
        """``metadata``, empty when it is not a mapping."""
        found = self.data.get("metadata")
        return found if isinstance(found, dict) else {}

    def with_data(self, data: dict[str, Any]) -> KubeObject | None:
        """Return the object that ``data`` describes, keeping the origin."""
        made = as_object(data, self.origin)
        return None if isinstance(made, str) else made


@dataclass(slots=True)
class ObjectSet:
    """The objects of one root, with what went wrong and which files were read."""

    objects: list[KubeObject] = field(default_factory=list)
    warnings: list[StackWarning] = field(default_factory=list)
    files: set[str] = field(default_factory=set)

    def warn(
        self, code: str, message: str, file: str | None = None, line: int | None = None
    ) -> None:
        """Record a problem that did not stop the parse."""
        origin = Origin(file=file, line=line) if file is not None else None
        self.warnings.append(StackWarning(code=code, message=message, origin=origin))

    def merge(self, other: ObjectSet) -> None:
        """Add everything ``other`` holds."""
        self.objects.extend(other.objects)
        self.warnings.extend(other.warnings)
        self.files |= other.files


def as_object(data: Mapping[str, Any], origin: Origin) -> KubeObject | str:
    """Return the object a mapping describes, or why it is not one."""
    api, kind = data.get("apiVersion"), data.get("kind")
    if not isinstance(api, str) or not isinstance(kind, str) or not api or not kind:
        return "it has no apiVersion and kind"
    metadata = data.get("metadata")
    meta = metadata if isinstance(metadata, dict) else {}
    name = meta.get("name")
    if isinstance(name, int | float) and not isinstance(name, bool):
        name = str(name)
    group, _, version = api.rpartition("/")
    if group == _INSTALLER:
        name = kind.lower()  # the installer's own files have no metadata
    if not isinstance(name, str) or not name:
        generated = meta.get("generateName")
        if not isinstance(generated, str) or not generated:
            return f"{kind} has no metadata.name"
        name = generated.rstrip("-")
    namespace = meta.get("namespace")
    if kind in CLUSTER_KINDS or group == _INSTALLER:
        namespace = ""
    elif not isinstance(namespace, str) or not namespace:
        namespace = "default"
    return KubeObject(group, version, kind, name, namespace, dict(data), origin)


def _flat(data: object, line: int, depth: int = 0) -> Iterator[tuple[dict[str, Any], int]]:
    """Yield the mappings in a document; a ``List`` holds several."""
    if isinstance(data, list) and depth == 0:
        for item in data:
            yield from _flat(item, line, 1)
        return
    if not isinstance(data, dict):
        return
    here = data.line if isinstance(data, MarkedDict) and data.line is not None else line
    items = data.get("items")
    kind = data.get("kind")
    if isinstance(kind, str) and kind.endswith("List") and isinstance(items, list) and depth < 4:
        for item in items:
            yield from _flat(item, here, depth + 1)
        return
    yield data, here


def objects_in(text: str, file: str, *, lines: bool = True) -> ObjectSet:
    """Read every object in a YAML or JSON stream.

    Args:
        text: The stream.
        file: The file it comes from, for origins and warnings.
        lines: Whether line numbers of the text are line numbers of the file; a rendered
            template's are not.

    Returns:
        The objects, and a warning for each document or object that could not be read.
    """
    found = ObjectSet(files={file})
    for document in read_documents(text):
        if document.problem is not None:
            message = f"a Kubernetes document was not read: {document.problem}"
            found.warn("kubernetes_document", message, file, document.line if lines else None)
            continue
        for data, line in _flat(document.data, document.line):
            at = line if lines else None
            made = as_object(data, Origin(file=file, line=at))
            if isinstance(made, str):
                if data:
                    found.warn("kubernetes_object", f"an object was not read: {made}", file, at)
                continue
            found.objects.append(made)
    return found


def last_wins(objects: Iterable[KubeObject]) -> tuple[list[KubeObject], list[KubeObject]]:
    """Return the objects a cluster ends with, and the ones a later declaration replaced.

    Applying two objects of the same kind, namespace and name leaves the last one.
    """
    kept: dict[tuple[str, str, str, str], KubeObject] = {}
    replaced: list[KubeObject] = []
    for item in objects:
        old = kept.pop(item.key, None)
        if old is not None:
            replaced.append(old)
        kept[item.key] = item
    return list(kept.values()), replaced


def moved(item: KubeObject, namespace: str) -> KubeObject:
    """Return ``item`` in another namespace."""
    metadata = {**item.metadata, "namespace": namespace}
    return replace(item, namespace=namespace, data={**item.data, "metadata": metadata})
