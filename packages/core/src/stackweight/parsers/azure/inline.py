"""Resources written inside another resource's properties.

Azure lets a virtual network list its subnets, a load balancer its pools and a virtual machine
its data disks. Each is a resource of its own with its own id, so it becomes one here, unless
the template also declares it on its own.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import Any, Final

from stackweight.parsers.azure.context import NEW_GUID
from stackweight.parsers.azure.identity import resource_id
from stackweight.parsers.azure.items import Item, read

__all__ = ["ATTACHED_DISK", "default_pool", "with_inline"]

ATTACHED_DISK: Final = "dataDisks"
"""The child kind used for the link between a virtual machine and one of its disks."""

_LISTS: Final[Mapping[str, tuple[str, ...]]] = {
    "microsoft.network/virtualnetworks": ("subnets", "virtualNetworkPeerings"),
    "microsoft.network/loadbalancers": (
        *("backendAddressPools", "probes", "loadBalancingRules", "inboundNatRules"),
        *("outboundRules", "inboundNatPools"),
    ),
}
"""The lists in ``properties`` whose members are resources, by type."""


def with_inline(items: Iterable[Item]) -> list[Item]:
    """Return the items with those written inside them, each id once.

    A reference to an existing resource that the same root deploys stands for the deployed one:
    a module often reads back a subnet that its virtual network lists.
    """
    given = _once(items)
    made = [i for i in given if not i.existing]
    known = {i.id.lower() for i in made}
    for item in list(made):
        for part in _parts(item):
            key = part.id.lower()
            if key not in known:
                known.add(key)
                made.append(part)
    return made + [i for i in given if i.existing and i.id.lower() not in known]


def _once(items: Iterable[Item]) -> list[Item]:
    """Return each deployed id once: deploying one again changes it and makes no second.

    The last one says how it ends up. One that may not be deployed at all, or whose name is not
    known, is kept, because it may stand for another resource.
    """
    given = list(items)
    last = {i.id.lower(): i for i in given if _is_certain(i)}
    return [i for i in given if not _is_certain(i) or last[i.id.lower()] is i]


def _is_certain(item: Item) -> bool:
    if item.existing or item.conditional or item.count is not None:
        return False
    # A new GUID is another one each time, although it is written the same here.
    blanks = item.deployment.engine.blanks.within(item.id)
    return all(b.identity and not b.key.startswith(NEW_GUID) for b in blanks)


def _parts(item: Item) -> Iterator[Item]:
    for kind in _LISTS.get(item.kind, ()):
        for position, body in _members(item.get("properties", kind)):
            yield item.part(kind, read(body, "name"), body, position)
    special = _SPECIAL.get(item.kind)
    if special is not None:
        yield from special(item)


def _members(value: Any) -> Iterator[tuple[int, Mapping[str, Any]]]:  # noqa: ANN401
    if isinstance(value, list):
        for position, member in enumerate(value):
            if isinstance(member, Mapping):
                yield position, member


# Node pools


def default_pool(item: Item) -> int | None:
    """Return the position of the pool that Terraform calls the default one."""
    pools = list(_members(item.get("properties", "agentPoolProfiles")))
    system = [i for i, p in pools if str(read(p, "mode") or "").lower() == "system"]
    return system[0] if system else (pools[0][0] if pools else None)


def _node_pools(item: Item) -> Iterator[Item]:
    first = default_pool(item)
    for position, body in _members(item.get("properties", "agentPoolProfiles")):
        if position != first:
            yield item.part("agentPools", read(body, "name"), {"properties": body}, position)


# Data disks


def _data_disks(item: Item) -> Iterator[Item]:
    for position, disk in _members(item.get("properties", "storageProfile", "dataDisks")):
        managed = read(disk, "managedDisk")
        managed = managed if isinstance(managed, Mapping) else {}
        link = item.part(ATTACHED_DISK, read(disk, "name"), disk, position)
        if read(managed, "id") is None and read(disk, "vhd") is None:
            made = _made_disk(item, disk, managed, position)
            link.body = {**disk, "managedDisk": {**managed, "id": made.id}}
            yield made
        yield link


def _made_disk(
    item: Item, disk: Mapping[str, Any], managed: Mapping[str, Any], position: int
) -> Item:
    """The managed disk that a virtual machine creates for a data disk."""
    deployment = item.deployment
    lun = read(disk, "lun")
    default = f"{item.short_name}_DataDisk_{lun if isinstance(lun, int) else position}"
    name = read(disk, "name")
    text = deployment.engine.evaluator.text(name) if name is not None else default
    made = item.part("disks", name, {}, position)
    made.id = resource_id(deployment.place.id, "Microsoft.Compute/disks", text)
    made.type, made.name, made.parent = "Microsoft.Compute/disks", text, None
    size = read(disk, "diskSizeGB")
    made.body = {
        "location": item.get("location"),
        "zones": item.get("zones"),
        "sku": {"name": read(managed, "storageAccountType")},
        "properties": {
            "diskSizeGB": size,
            "creationData": {"createOption": read(disk, "createOption") or "Empty"},
        },
    }
    made.traces = _moved(item, position)
    return made


def _moved(item: Item, position: int) -> dict[str, dict[str, bool]]:
    """Keep where the size and type came from when a disk leaves its machine."""
    base = f"properties.storageProfile.dataDisks.{position}"
    moves = {
        f"{base}.diskSizeGB": "properties.diskSizeGB",
        f"{base}.managedDisk.storageAccountType": "sku.name",
        "location": "location",
    }
    return {new: item.traces[old] for old, new in moves.items() if old in item.traces}


# Traffic Manager endpoints


def _endpoints(item: Item) -> Iterator[Item]:
    """The endpoints of a profile, each of the kind that its own type names."""
    for position, body in _members(item.get("properties", "endpoints")):
        kind = str(read(body, "type") or "").rpartition("/")[2]
        if kind:
            yield item.part(kind, read(body, "name"), body, position)


_SPECIAL: Final[Mapping[str, Callable[[Item], Iterator[Item]]]] = {
    "microsoft.containerservice/managedclusters": _node_pools,
    "microsoft.compute/virtualmachines": _data_disks,
    "microsoft.network/trafficmanagerprofiles": _endpoints,
}
