"""Azure resource ids and the scopes resources are deployed to."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Final

from stackweight.parsers.azure.blanks import Blank, Blanks

__all__ = ["GROUP_TYPE", "Place", "RootPlace", "child_id", "place_of", "resource_id", "split_id"]

GROUP_TYPE: Final = "microsoft.resources/resourcegroups"
_SCOPE: Final = re.compile(
    r"^(?:/subscriptions/(?P<sub>[^/]+))?(?:/resourceGroups/(?P<group>[^/]+))?"
    r"(?:/providers/Microsoft\.Management/managementGroups/(?P<mg>[^/]+))?$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Place:
    """A deployment scope. A part that is ``None`` does not apply at this level."""

    subscription: str | None = None
    group: str | None = None
    management_group: str | None = None

    @property
    def id(self) -> str:
        """The scope's id, empty for the tenant."""
        if self.management_group is not None:
            return f"/providers/Microsoft.Management/managementGroups/{self.management_group}"
        out = f"/subscriptions/{self.subscription}" if self.subscription is not None else ""
        return f"{out}/resourceGroups/{self.group}" if self.group is not None else out

    def in_group(self, group: str, subscription: str | None = None) -> Place:
        """Return a resource group of this or another subscription."""
        return Place(subscription or self.subscription, group)

    def at_subscription(self, subscription: str | None = None) -> Place:
        """Return the subscription around this scope, or another one."""
        return Place(subscription or self.subscription)


class RootPlace:
    """The scope a person picks when deploying: its ids are known only then."""

    def __init__(self, blanks: Blanks) -> None:
        """Make the stand-ins for the ids."""
        self.subscription = blanks.token(_named("subscription", "the subscription id"))
        self.group = blanks.token(_named("resourceGroup", "the resource group's name"))
        self.tenant = blanks.token(_named("tenant", "the tenant id"))
        self.management_group = blanks.token(
            _named("managementGroup", "the management group's name")
        )

    def at(self, scope: str) -> Place:
        """Return the place for a template's target scope."""
        match scope:
            case "subscription":
                return Place(self.subscription)
            case "managementGroup":
                return Place(None, None, self.management_group)
            case "tenant":
                return Place()
            case _:
                return Place(self.subscription, self.group)


def _named(key: str, what: str) -> Blank:
    reason = f"{what} is known only when the template is deployed"
    return Blank(key, f"{{{key}}}", frozenset({reason}), identity=True)


def place_of(id_: str, current: Place) -> Place | None:
    """Return the scope an id names, or ``None`` when it names something else."""
    match = _SCOPE.match(id_.rstrip("/"))
    if match is None:
        return None
    if match["mg"] is not None:
        return Place(None, None, match["mg"])
    if match["sub"] is None and match["group"] is not None:
        return replace(current, group=match["group"], management_group=None)
    return Place(match["sub"], match["group"])


def resource_id(base: str, type_: str, name: str) -> str:
    """Return the id of ``type_`` named ``name`` (``parent/child``) in the scope ``base``."""
    if type_.lower() == GROUP_TYPE:
        return f"{base.split('/resourceGroups/')[0]}/resourceGroups/{name}"
    namespace, *types = type_.split("/")
    names = name.split("/")
    parts = [f"{t}/{n}" for t, n in zip(types, names, strict=False)]
    parts.extend(types[len(names) :])  # a type with fewer names than segments, as written
    return f"{base}/providers/{namespace}/{'/'.join(parts)}"


def child_id(parent: str, kind: str, name: str) -> str:
    """Return the id of a child, such as a subnet, of the resource ``parent``."""
    return f"{parent}/{kind}/{name}"


def split_id(id_: str) -> tuple[str, str] | None:
    """Return the type and full name an id ends with, or ``None`` when it has none."""
    _, mark, tail = id_.rpartition("/providers/")
    if not mark:
        match = _SCOPE.match(id_)
        return (
            ("Microsoft.Resources/resourceGroups", match["group"])
            if (match is not None and match["group"])
            else None
        )
    namespace, *rest = tail.strip("/").split("/")
    if not rest or not namespace:
        return None
    return "/".join([namespace, *rest[::2]]), "/".join(rest[1::2])
