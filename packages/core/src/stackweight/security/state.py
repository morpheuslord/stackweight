"""Read from a Terraform state which running resource each address is, and what was applied.

A state holds every setting of every resource, passwords among them. Taken from it are identifiers,
the few settings that ``kinds.yaml`` lists, the rules of firewalls and the names of policies;
nothing else of it is kept.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from stackweight.errors import StackweightError
from stackweight.security.assets import port_span, protocol_word
from stackweight.security.code_rules import same_address
from stackweight.security.kinds import kinds, kinds_of_type
from stackweight.security.model import LiveApplied, LiveCloud, LiveRule

__all__ = ["State", "StateError", "read_state", "with_state"]

_IDS: Final = ("arn", "id", "self_link")
_GROUP: Final = frozenset({"aws_security_group", "aws_default_security_group"})
_RULES: Final = frozenset({"aws_security_group_rule", "aws_vpc_security_group_ingress_rule"})
_LONGEST: Final = 2048
_MAX_BYTES: Final = 500_000_000


class StateError(StackweightError):
    """The Terraform state cannot be read."""


@dataclass(slots=True)
class State:
    """What a state says of the resources it manages, by their address.

    Attributes:
        ids: The identifiers of each.
        applied: What was applied for each.
    """

    ids: dict[str, list[str]] = field(default_factory=dict)
    applied: dict[str, LiveApplied] = field(default_factory=dict)


def read_state(path: Path) -> State:
    """Return what a state says of the resources it manages.

    Args:
        path: A state file, or what ``terraform state pull`` prints.

    Raises:
        StateError: The file is too large, is no JSON, or is no state.
    """
    try:
        if path.stat().st_size > _MAX_BYTES:
            msg = f"{path} is larger than {_MAX_BYTES // 1_000_000} MB"
            raise StateError(msg)
        found = json.loads(path.read_bytes())
    except (OSError, ValueError, RecursionError):
        msg = f"{path} can't be read as a Terraform state"
        raise StateError(msg) from None
    rows = found.get("resources") if isinstance(found, dict) else None
    if not isinstance(rows, list):
        msg = f"{path} is not a Terraform state of version 4 (Terraform 0.12 or newer, or OpenTofu)"
        raise StateError(msg)
    rows_: dict[str, tuple[str, Mapping[str, Any]]] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("mode") != "managed":
            continue
        base = ".".join(
            str(row[k]) for k in ("module", "type", "name") if isinstance(row.get(k), str)
        )
        for one in row.get("instances") or []:
            if isinstance(one, dict) and isinstance(one.get("attributes"), dict):
                address = base + _index(one.get("index_key"))
                rows_[address] = (str(row.get("type")), one["attributes"])
    ids = {a: found for a, (_, held) in rows_.items() if (found := _ids(held))}
    return State(ids, _Applied(rows_).all())


class _Applied:
    """What was applied, with rules and policies put on the firewall and the role they are for."""

    def __init__(self, rows: Mapping[str, tuple[str, Mapping[str, Any]]]) -> None:
        self.rows = rows
        self.groups = self._by("aws_security_group", "id")
        self.roles = self._by("aws_iam_role", "name") | self._by("aws_iam_role", "id")
        self.rules: dict[str, list[LiveRule]] = {}
        self.policies: dict[str, list[str]] = {}
        for kind, held in rows.values():
            self._note(kind, held)

    def _by(self, kind: str, name: str) -> dict[str, str]:
        return {
            str(held[name]): address
            for address, (type_, held) in self.rows.items()
            if type_ == kind and held.get(name)
        }

    def _note(self, kind: str, held: Mapping[str, Any]) -> None:
        group = self.groups.get(str(held.get("security_group_id")))
        if group is not None and kind in _RULES and held.get("type") != "egress":
            self.rules.setdefault(group, []).extend(self._let_in(held, group))
        role = self.roles.get(str(held.get("role")))
        named = {"aws_iam_role_policy": "name", "aws_iam_role_policy_attachment": "policy_arn"}
        if role is not None and kind in named:
            name = str(held.get(named[kind])).rpartition("/")[2]
            self.policies.setdefault(role, []).append(name[:512])

    def all(self) -> dict[str, LiveApplied]:
        out = {}
        for address, (kind, held) in self.rows.items():
            if kind not in kinds_of_type():
                continue
            wanted = [k for native in kinds_of_type()[kind] for k in kinds()[native].same]
            settings: dict[str, bool | int | float | str | None] = {
                name: value[:512] if isinstance(value, str) else value
                for name in wanted
                if isinstance(value := held.get(name), bool | int | float | str)
            }
            item = LiveApplied(
                settings=settings,
                rules=self.rules.get(address, []),
                inline=[
                    rule
                    for block in _objects(held.get("ingress") if kind in _GROUP else None)
                    for rule in self._let_in(block, address)
                ],
                policies=self.policies.get(address, []),
                seen=_seen(held) if kind == "aws_iam_role" else [],
            )
            out[address] = item
        return out

    def _let_in(self, block: Mapping[str, Any], own: str) -> Iterator[LiveRule]:
        protocol = protocol_word(block.get("ip_protocol") or block.get("protocol"))
        ports = port_span(block.get("from_port"), block.get("to_port"), protocol)
        for name in ("cidr_blocks", "ipv6_cidr_blocks", "cidr_ipv4", "cidr_ipv6"):
            for source in _texts(block.get(name)):
                yield LiveRule(
                    source=same_address(source), kind="address", ports=ports, protocol=protocol
                )
        members = [
            t
            for name in (
                *("security_groups", "source_security_group_id", "referenced_security_group_id"),
            )
            for t in _texts(block.get(name))
        ]
        for member in [self.groups.get(m, m) for m in members] + [own] * (
            block.get("self") is True
        ):
            yield LiveRule(source=member, kind="group", ports=ports, protocol=protocol)
        for name in ("prefix_list_ids", "prefix_list_id"):
            for source in _texts(block.get(name)):
                yield LiveRule(source=source, kind="service", ports=ports, protocol=protocol)


def _seen(role: Mapping[str, Any]) -> list[str]:
    names = [str(b["name"])[:512] for b in _objects(role.get("inline_policy")) if b.get("name")]
    return names + [a.rpartition("/")[2][:512] for a in _texts(role.get("managed_policy_arns"))]


def _objects(value: object) -> list[Mapping[str, Any]]:
    return [v for v in value if isinstance(v, Mapping)] if isinstance(value, list) else []


def _texts(value: object) -> list[str]:
    held = value if isinstance(value, list) else [value]
    return [v for v in held if isinstance(v, str) and 0 < len(v) <= _LONGEST]


def with_state(live: LiveCloud, state: State) -> LiveCloud:
    """Return the running cloud with the address and the applied settings that the state knows."""
    known: dict[tuple[str, str], list[str]] = {}
    for item in live.resources:
        for name in dict.fromkeys((item.id, item.id.replace(":", "/").rpartition("/")[2])):
            for type_ in kinds()[item.kind].types if item.kind in kinds() else ():
                known.setdefault((type_, name), []).append(item.id)
    found: dict[str, str] = {}
    for address, identifiers in state.ids.items():
        type_ = _type(address)
        for identifier in identifiers if type_ in kinds_of_type() else ():
            ids = known.get((type_, identifier), [])
            if len(ids) == 1:
                found[address] = ids[0]
                break
    return live.model_copy(update={"addresses": found, "applied": state.applied})


def _type(address: str) -> str:
    """Return the type in an address, which may have modules before it and an index after."""
    plain = re.sub(r"\[[^\]]*\]", "", address).split(".")
    return plain[-2] if len(plain) > 1 else ""


def _ids(held: Mapping[str, Any]) -> list[str]:
    return [v for v in (held.get(k) for k in _IDS) if isinstance(v, str) and v]


def _index(key: object) -> str:
    if key is None:
        return ""
    return f"[{json.dumps(key)}]" if isinstance(key, str) else f"[{key}]"
