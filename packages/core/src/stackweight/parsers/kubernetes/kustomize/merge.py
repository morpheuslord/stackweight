"""Strategic merge patches, with the merge keys the Kubernetes API defines.

A patch names only what changes. Mappings merge, ``null`` removes a field, and most lists are
replaced; but a list whose items have a merge key (containers by ``name``, ports by
``containerPort``) is merged item by item
(https://kubernetes.io/docs/tasks/manage-kubernetes-objects/update-api-object-kubectl-patch/).
The keys are the ``patchMergeKey`` marks of the API's own types
(https://kubernetes.io/docs/reference/generated/kubernetes-api/v1.35/). Types the API does not
know, such as an Argo Rollout, have none, so their lists are replaced.
"""

from __future__ import annotations

from typing import Any, Final

from stackweight.parsers.kubernetes.kustomize.data import copied

__all__ = ["DELETED", "merge_patch"]

DELETED: Final = object()
"""What a patch with ``$patch: delete`` leaves."""

_KEYS: Final[dict[str, tuple[str, ...]]] = {
    "containers": ("name",),
    "initContainers": ("name",),
    "ephemeralContainers": ("name",),
    "env": ("name",),
    "volumes": ("name",),
    "volumeMounts": ("mountPath",),
    "volumeDevices": ("devicePath",),
    "ports": ("containerPort", "port"),
    "hostAliases": ("ip",),
    "imagePullSecrets": ("name",),
    "resourceClaims": ("name",),
    "topologySpreadConstraints": ("topologyKey",),
    "secrets": ("name",),
    "webhooks": ("name",),
    "ownerReferences": ("uid",),
    "conditions": ("type",),
}
"""Lists that merge, and the field that names an item."""

_PLAIN_LISTS: Final = frozenset({"finalizers"})
"""Lists of texts that are added to."""
_API_GROUPS: Final = (
    *("", "apps", "batch", "autoscaling", "policy", "extensions"),
    *("admissionregistration.k8s.io", "networking.k8s.io", "storage.k8s.io"),
    *("rbac.authorization.k8s.io", "scheduling.k8s.io", "apiregistration.k8s.io"),
)


def _is_named(item: object, key: str) -> bool:
    return (
        isinstance(item, dict)
        and (key in item or "$patch" in item)
        and not isinstance(item.get(key), dict | list)
    )


def _merge_key(field: str, items: list[Any]) -> str | None:
    """Return the key that names the items of a list, or ``None`` when it is replaced."""
    keys = [k for k in _KEYS.get(field, ()) if items and all(_is_named(i, k) for i in items)]
    # An item with an order such as "$patch: delete" fits every key; the others tell which it is.
    return next((k for k in keys if any(k in i for i in items)), keys[0] if keys else None)


def _merge_list(old: list[Any], new: list[Any], key: str) -> list[Any]:
    kept = [item for item in new if not (isinstance(item, dict) and item.get("$patch"))]
    if any(item.get("$patch") == "replace" for item in new if isinstance(item, dict)):
        return [_clean(item) for item in kept]
    out, added = list(old), []
    where = {item.get(key): i for i, item in enumerate(out) if isinstance(item, dict)}
    gone: set[object] = set()
    for item in new:
        name = item.get(key)
        if item.get("$patch") == "delete":
            gone.add(name)
            continue
        if name in where:
            index = where[name]
            out[index] = _merge(out[index], item, api=True)
        else:
            added.append(_clean(item))  # kustomize puts new items first
    out = [*added, *out]
    return [i for i in out if not (isinstance(i, dict) and i.get(key) in gone)] if gone else out


def _clean(value: Any) -> Any:  # noqa: ANN401
    """Return new data without the patch's own directives and removals."""
    if isinstance(value, dict):
        return {
            k: _clean(v)
            for k, v in value.items()
            if v is not None and not (isinstance(k, str) and k.startswith("$"))
        }
    return [_clean(v) for v in value] if isinstance(value, list) else value


def _merge(old: Any, patch: dict[str, Any], *, api: bool) -> Any:  # noqa: ANN401
    order = patch.get("$patch")
    if order == "delete":
        return DELETED
    if order == "replace" or not isinstance(old, dict):
        return _clean(patch)
    for key, value in patch.items():
        if isinstance(key, str) and key.startswith("$"):
            if key.startswith("$deleteFromPrimitiveList/") and isinstance(value, list):
                name = key.partition("/")[2]
                if isinstance(old.get(name), list):
                    old[name] = [v for v in old[name] if v not in value]
            continue
        before = old.get(key)
        if value is None:
            old.pop(key, None)
        elif isinstance(value, dict):
            merged = _merge(before, value, api=api)
            if merged is DELETED:
                old.pop(key, None)
            else:
                old[key] = merged
        elif isinstance(value, list) and isinstance(before, list) and api:
            by = _merge_key(key, value) if _merge_key(key, before) or not before else None
            if by is not None:
                old[key] = _merge_list(before, value, by)
            elif key in _PLAIN_LISTS:
                old[key] = [*before, *(v for v in value if v not in before)]
            else:
                old[key] = _clean(value)
        else:
            old[key] = _clean(value)
    return old


def merge_patch(data: dict[str, Any], patch: dict[str, Any], group: str) -> Any:  # noqa: ANN401
    """Merge ``patch`` into ``data`` in place.

    Args:
        data: The object.
        patch: The patch.
        group: The object's API group, which decides whether lists have merge keys.

    Returns:
        The merged object, or :data:`DELETED`.
    """
    return _merge(data, copied(patch), api=group in _API_GROUPS)
