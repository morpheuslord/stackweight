"""What two deployments both declare: one real thing, counted once.

Two deployments may declare the same bucket, by accident or because one adopted the other's.
Only one of them exists, so only one is paid for. They are recognised by a name that can exist
once (see :mod:`stackweight.history.identity`). Two things stop it from guessing: the same code
deployed for two environments has the same names in two accounts, and a name that everyone uses
says nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Final

from stackweight.history.identity import Identity, account_of, identities, same_scope
from stackweight.models.parsed_stack import Deployment, Overlap, ParsedStack
from stackweight.models.resource import Resource

__all__ = ["BOTH", "find_overlaps"]

BOTH: Final = "both"
"""The owner of two declarations that are two things after all."""

_SAME_CODE: Final = 0.6
"""Share of equal local addresses above which two roots are one piece of code deployed twice."""
_FEW: Final = 3


def _local(address: str) -> str:
    head, mark, rest = address.partition(":")
    return rest if mark and "[" not in head else address


def _same_code(a: list[Resource], b: list[Resource]) -> bool:
    """Whether two deployments are the same code, such as one folder per environment."""
    one, two = ({_local(r.address) for r in side if r.mode == "managed"} for side in (a, b))
    if min(len(one), len(two)) < _FEW:
        return False
    return len(one & two) / len(one | two) >= _SAME_CODE


def find_overlaps(
    stack: ParsedStack, owners: Mapping[str, str], copy_word: Callable[[str], str | None]
) -> list[Overlap]:
    """Return what live deployments declare more than once.

    Args:
        stack: The system, with the deployments in order.
        owners: The deployment somebody chose for a thing, by either address, or :data:`BOTH`.
        copy_word: Returns the word in a folder's name that makes it look like a test copy.
    """
    live = [d for d in stack.deployments if d.role == "live"]
    if len(live) < 2:
        return []
    order = {d.name: i for i, d in enumerate(live)}
    members: dict[str, list[Resource]] = {d.name: [] for d in live}
    named: dict[tuple[str, str], list[tuple[Resource, Identity]]] = {}
    for resource in stack.resources:
        if resource.deployment not in members:
            continue
        members[resource.deployment].append(resource)
        if resource.mode != "managed" or resource.derived_from is not None:
            continue
        for identity in identities(resource):
            named.setdefault((identity.family, identity.value), []).append((resource, identity))
    accounts = {
        name: {a for r in found if (a := account_of(r)) is not None}
        for name, found in members.items()
    }
    apart: dict[tuple[str, str], bool] = {}

    def in_other_accounts(a: str, b: str) -> bool:
        """Whether equal names in two deployments may well be two things."""
        key = (a, b) if a < b else (b, a)
        if key not in apart:
            by_name: dict[str, Deployment] = {d.name: d for d in live}
            one, two = by_name[key[0]], by_name[key[1]]
            known = accounts[key[0]], accounts[key[1]]
            apart[key] = (
                (bool(known[0]) and bool(known[1]) and not known[0] & known[1])
                or copy_word(one.root) != copy_word(two.root)
                or (one.framework == two.framework
                    and _same_code(members[key[0]], members[key[1]]))
            )  # fmt: skip
        return apart[key]

    out: list[Overlap] = []
    done: set[str] = set()
    for found in named.values():
        if len(found) < 2:
            continue
        found.sort(key=lambda f: (order[f[0].deployment or ""], f[0].address))
        while found:
            first, identity = found[0]
            same = [
                r
                for r, other in found[1:]
                if r.deployment != first.deployment
                and r.address not in done
                and same_scope(identity, other)
                and (
                    identity.scope == "global"
                    or not in_other_accounts(first.deployment or "", r.deployment or "")
                )
            ]
            found = found[1:]
            if not same or first.address in done:
                continue
            overlap = _owned([first, *same], identity, owners)
            done |= {first.address, *(r.address for r in same)}
            if overlap is not None:
                out.append(overlap)
    return sorted(out, key=lambda o: o.address)


def _owned(group: list[Resource], identity: Identity, owners: Mapping[str, str]) -> Overlap | None:
    chosen = next((owners[r.address] for r in group if r.address in owners), None)
    if chosen == BOTH:
        return None
    owner = next((r for r in group if r.deployment == chosen), None)
    decided = owner is not None
    owner = owner or group[0]
    who = "both are" if len(group) == 2 else f"all {len(group)} are"
    what = f"the {identity.noun}" if identity.family != "id" else f"the {identity.noun} with the id"
    return Overlap(
        address=owner.address,
        others=[r.address for r in group if r is not owner],
        reason=f"{who} {what} {identity.value}",
        decided=decided,
    )
