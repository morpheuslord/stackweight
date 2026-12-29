"""Add what the code of a private access service leaves out: the account that is billed.

Twingate and Tailscale charge for the people of the account, not for a network, a connector or
a key. So a stack that declares any of them gets one more resource, the account, with what the
code says about it: how many people it names, and the lowest plan that has what is used.
Machines and containers that run the program of such a service are marked with its name.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any, Final

from stackweight.graph.hujson import read_hujson
from stackweight.graph.outside import settings_of
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, JSONValue, Source
from stackweight.private_access import (
    CLIENTS,
    AccessService,
    client_of_chart,
    client_of_image,
    clients_in_script,
)
from stackweight.providers import GLOBAL_REGION

__all__ = ["ACCOUNTS", "CLIENT", "access_accounts", "access_client", "with_access_client"]

ACCOUNTS: Final[Mapping[str, str]] = {
    "twingate": "twingate_account",
    "tailscale": "tailscale_tailnet",
}
"""The resource type that stands for the billed account of each service."""
CLIENT: Final = "private_access_client"
"""The attribute that names the program a machine or a container runs."""

_PLANS: Final[Mapping[str, tuple[str, ...]]] = {
    "twingate": ("starter", "teams", "business", "enterprise"),
    "tailscale": ("personal", "standard", "premium", "enterprise"),
}
_TWINGATE_LIMITS: Final = (
    ("twingate_remote_network", (10, 20, 100)),
    ("twingate_resource", (50, 100, 300)),
)
"""How many of each a plan holds, from Starter on (https://www.twingate.com/pricing)."""
_ACL_GROUPS: Final = (3, 10, 300)
"""How many groups the policy file of each plan holds (https://tailscale.com/pricing)."""
_SCRIPTS: Final = ("user_data", "user_data_base64", "custom_data", "metadata_startup_script")
_CONTAINERS: Final = ("container_definitions", "containers", "container", "template")
_EMAIL: Final = re.compile(r"[^\s@:]+@[^\s@:]+\.[^\s@:]+")


def _plain(resource: Resource, name: str) -> JSONValue:
    value = resource.attributes.get(name)
    return None if value is None or value.is_unknown else value.value


def _step(count: int, limits: tuple[int, ...]) -> int:
    return sum(count > limit for limit in limits)


def _members(resources: Iterable[Resource]) -> set[str]:
    """Return the members of Twingate groups; an unknown list gives those it does name."""
    out: set[str] = set()
    for group in resources:
        value = group.attributes.get("user_ids")
        if value is not None and isinstance(value.value, list):
            out.update(str(v) for v in value.value if v)
    return out


def _twingate(by_type: Mapping[str, list[Resource]]) -> tuple[int, int, int]:
    people = [u for u in by_type.get("twingate_user", ()) if _plain(u, "is_active") is not False]
    step = max(_step(len(by_type.get(t, ())), limits) for t, limits in _TWINGATE_LIMITS)
    timed = any("access_policy" in r.attributes for r in by_type.get("twingate_resource", ()))
    if timed or "twingate_service_account" in by_type:
        step = max(step, 2)
    return len(people) or len(_members(by_type.get("twingate_group", ()))), step, 0


def _policy_people(policy: Mapping[str, Any]) -> set[str]:
    named: list[object] = [policy.get("groups"), policy.get("acls"), policy.get("grants")]
    named += [policy.get("ssh"), policy.get("tagOwners"), policy.get("autoApprovers")]
    found: set[str] = set()
    while named:
        item = named.pop()
        if isinstance(item, Mapping):
            named += list(item.values())
        elif isinstance(item, list):
            named += item
        elif isinstance(item, str) and _EMAIL.fullmatch(item):
            found.add(item.lower())
    return found


def _tailscale(by_type: Mapping[str, list[Resource]]) -> tuple[int, int, int]:
    people: set[str] = set()
    step = 0
    for resource in by_type.get("tailscale_acl", ()):
        policy = read_hujson(_plain(resource, "acl")) or {}
        people |= _policy_people(policy)
        groups = policy.get("groups")
        step = max(step, _step(len(groups) if isinstance(groups, Mapping) else 0, _ACL_GROUPS))
    if "tailscale_logstream_configuration" in by_type:
        step = max(step, 2)
    if "tailscale_posture_integration" in by_type:
        step = max(step, 1)
    tagged = sum(
        bool(_plain(r, "tags"))
        for t in ("tailscale_tailnet_key", "tailscale_device_tags")
        for r in by_type.get(t, ())
    )
    return len(people), step, tagged


def access_accounts(resources: Iterable[Resource]) -> tuple[list[Resource], list[Edge]]:
    """Return one account for each private access service that the stack configures."""
    declared: dict[str, dict[str, list[Resource]]] = {}
    for resource in resources:
        if resource.provider in ACCOUNTS and resource.mode == "managed":
            by_type = declared.setdefault(resource.provider, {})
            by_type.setdefault(resource.type, []).append(resource)
    accounts, edges = list[Resource](), list[Edge]()
    for provider, by_type in sorted(declared.items()):
        people, step, tagged = (_twingate if provider == "twingate" else _tailscale)(by_type)
        first = min((r for found in by_type.values() for r in found), key=lambda r: r.address)
        attributes = {
            "least_plan": AttrValue(value=_PLANS[provider][step], source=Source.DERIVED),
        }
        if people:
            attributes["declared_users"] = AttrValue(value=people, source=Source.DERIVED)
        if tagged:
            attributes["tagged_devices"] = AttrValue(value=tagged, source=Source.DERIVED)
        account = Resource(
            address=f"{ACCOUNTS[provider]}.plan",
            provider=first.provider,
            type=ACCOUNTS[provider],
            name="plan",
            attributes=attributes,
            placement=Placement(region=AttrValue(value=GLOBAL_REGION, source=Source.DEFAULT)),
            derived_from=first.address,
            source_ref=first.source_ref,
            deployment=first.deployment,
        )
        accounts.append(account)
        edges.append(Edge(source=first.address, target=account.address, kind=EdgeKind.DERIVED))
    return accounts, edges


def access_client(resource: Resource) -> AccessService | None:
    """Return the service whose program a machine, container or chart runs, or ``None``."""
    attributes = resource.attributes
    if resource.type.startswith("helm_"):
        return client_of_chart({n: _plain(resource, n) for n in ("chart", "repository")})
    for name in _SCRIPTS:
        value = attributes.get(name)
        if value is not None and isinstance(value.value, str):
            found = clients_in_script(value.value)
            if found:
                return found[0]
    for name in _CONTAINERS:
        value = attributes.get(name)
        if value is None:
            continue
        for key, text in settings_of(value.value):
            client = client_of_image(text) if key in ("image", "containerImage") else None
            if client is not None:
                return client
    return None


def with_access_client(resource: Resource) -> Resource:
    """Return the resource marked with the private access program it runs, if any."""
    client = access_client(resource) if resource.mode == "managed" else None
    if client is None:
        return resource
    note = AttrValue(value=CLIENTS[client], source=Source.DERIVED)
    return resource.model_copy(update={"attributes": {**resource.attributes, CLIENT: note}})
