"""Who gets in to what has no network of its own on AWS: buckets, queues, functions and the like.

A resource policy decides there, and a condition in it turns "everybody" into somebody. cloudg
writes down the statements that are about everybody; here each condition is asked what it says to a
stranger on the internet, who has no account, network or resource that the policy could know. What
the stranger chooses, such as to use HTTPS, stops nobody. A condition that is not known here leaves
the answer open.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any, Final

from stackweight.security.addresses import network
from stackweight.security.assets import Asset, objects, strings
from stackweight.security.gates import from_anyone
from stackweight.security.model import LiveDoor, LiveNetworkRule, LiveRule, LiveWall

__all__ = ["doors", "names"]

type _Said = bool | None
"""Whether something holds for a stranger; ``None`` when that can't be told."""

_THEIRS: Final = frozenset(
    {
        *("aws:securetransport", "aws:referer", "aws:useragent", "s3:x-amz-acl", "s3:prefix"),
        *("s3:delimiter", "s3:max-keys", "s3:tlsversion", "sns:protocol", "sns:endpoint"),
        *("s3:signatureversion", "s3:authtype", "aws:multifactorauthpresent"),
    }
)
"""What the one who asks chooses. Nobody is kept out by it for long."""

_UNKNOWN_TO_THEM: Final = re.compile(
    r"aws:(principal(orgid|orgpaths|account|arn|tag/.*|isawsservice|servicename|serviceidentity.*)"
    r"|source(vpc|vpce|vpcarn|arn|account|owner|orgid|orgpaths)|vpcsourceip|userid|username"
    r"|viaawsservice|calledvia.*)|s3:dataaccesspoint(account|arn)|kms:.*"
)
"""What a stranger's request does not have, or not with a value that a policy would name."""

_URL: Final = "lambda:functionurlauthtype"
_BY_URL: Final = "lambda:invokedviafunctionurl"
_HOLDS_WITHOUT: Final = re.compile(r"ifexists$|^forallvalues:|not|^null$")
_ANY: Final = "any"

_POLICY: Final[Mapping[str, tuple[str, str, str | None]]] = {
    "sqs:": ("its policy lets everyone in", "its policy lets nobody outside in", None),
    "sns:": ("its policy lets everyone in", "its policy lets nobody outside in", None),
    "ecr:repository": ("its policy lets everyone in", "its policy lets nobody outside in", None),
    "es:domain": (
        "it has a public address, and its access policy lets everyone in",
        "its access policy lets nobody outside in",
        "443",
    ),
}
_UNREAD: Final = "whom its policy lets in was not read"


def names(links: Iterable[tuple[Asset, Asset, str]]) -> dict[str, list[Asset]]:
    """Return the public domain names of each API, by the id of the API."""
    out: dict[str, list[Asset]] = {}
    for source, target, _ in links:
        if "/domainnames/" in source.id and source.metadata.get("private") is not True:
            out.setdefault(target.id, []).append(source)
    return out


def doors(asset: Asset, named: Mapping[str, list[Asset]] | None = None) -> list[LiveDoor] | None:
    """Return the ways in to a resource that a setting decides about.

    ``None`` for every other kind, and when the file is of a cloudg that does not write down whom a
    policy lets in. ``named`` are the domain names of each API.
    """
    data = asset.metadata
    if asset.native == "eks:cluster":
        return _control_plane(data)
    if "public_statements" not in data:
        return None
    if asset.native == "s3:":
        return [_bucket(data)]
    if asset.native == "lambda:function":
        return _function(data)
    if asset.native == "apigateway:restapis":
        return [_api(data, (named or {}).get(asset.id, []))]
    if asset.native == "es:domain" and data.get("in_vpc"):
        return None  # its network decides
    words = _POLICY.get(asset.native)
    if words is None:
        return None
    lets = _lets(data.get("public_statements"))
    return [_door(lets, words[0], words[1], words[2])]


def _door(lets: _Said, yes: str, no: str, ports: str | None = None) -> LiveDoor:
    unread = "a condition in its policy decides, and what it says here is not known"
    note = unread if lets is None else yes if lets else no
    return LiveDoor(name="setting", address=lets, address_note=note, listens=ports)


# -- a policy ------------------------------------------------------------------------------------


def _lets(
    listed: object, action: str | None = None, known: Mapping[str, str] | None = None
) -> _Said:
    """Return whether a policy lets a stranger in.

    A refusal wins over whatever lets them in, for the actions that it names. One that names
    everybody but somebody is about a stranger too.

    Args:
        listed: The statements about everybody; anything but a list was not read.
        action: Only this action counts, such as ``lambda:invokefunction``.
        known: What a stranger's request says of itself, by the key of a condition.
    """
    if not isinstance(listed, list):
        return None
    said = [(one, _holds(one, known or {})) for one in objects(listed)]
    refused = [(one, holds) for one, holds in said if one.get("effect") == "Deny"]
    sure = [one for one, holds in refused if holds is True]
    perhaps = [one for one, holds in refused if holds is None]
    out: _Said = False
    for one, holds in said:
        if one.get("effect") != "Allow" or holds is False:
            continue
        named = [a.lower() for a in strings(one.get("actions"))] or ["*"]
        if action is not None:
            named = [action] if _is_about(one, action) else []
        left = [a for a in named if not any(_is_about(d, a) for d in sure)]
        if not left:
            continue
        if holds is not None and any(not any(_is_about(d, a) for d in perhaps) for a in left):
            return True
        out = None
    return out


def _is_about(statement: Mapping[str, Any], action: str) -> bool:
    """Whether a statement is about an action, or about all that a pattern of actions stands for."""
    without = strings(statement.get("not_actions"))
    fits = any(
        re.fullmatch(re.escape(n.lower()).replace(r"\*", ".*").replace(r"\?", "."), action)
        for n in without or strings(statement.get("actions"))
    )
    return fits if not without else not fits and "*" not in action


def _holds(statement: Mapping[str, Any], known: Mapping[str, str]) -> bool | str | None:
    """Return whether all conditions hold for a stranger; ``any`` when they may choose."""
    conditions = statement.get("conditions")
    out: bool | str | None = True
    for operator, block in (conditions if isinstance(conditions, Mapping) else {}).items():
        for key, values in (block if isinstance(block, Mapping) else {}).items():
            found = _condition(str(operator).lower(), str(key).lower(), strings(values), known)
            if found is False:
                return False
            out = None if found is None or out is None else _ANY if _ANY in (found, out) else True
    return out


def _condition(
    operator: str, key: str, values: list[str], known: Mapping[str, str]
) -> bool | str | None:
    if key in known:
        negated = "not" in operator
        return (known[key].lower() in {v.lower() for v in values}) is not negated
    if key == "aws:sourceip":
        wide = any(_is_wide([v]) for v in values) or _is_wide(values)
        return wide is not ("notipaddress" in operator)
    if key in _THEIRS:
        return _ANY
    if key == _URL or _UNKNOWN_TO_THEM.fullmatch(key):
        if operator == "null":
            return "true" in {v.lower() for v in values}
        if "not" not in operator and "*" in values:
            return None  # any value will do, and whether a stranger can have one is not known here
        return _HOLDS_WITHOUT.search(operator) is not None
    return None


def _is_wide(ranges: Iterable[str]) -> bool:
    """Whether ranges are the internet together."""
    rules = [LiveRule(source=r, kind="address", ports="1") for r in ranges if network(r)]
    return bool(from_anyone(rules, "v4") or from_anyone(rules, "v6"))


# -- each kind -----------------------------------------------------------------------------------


def _bucket(data: Mapping[str, Any]) -> LiveDoor:
    """Return the way in to a bucket: its policy or its access list, unless a block stops them."""
    blocks = [data.get("public_access_block"), data.get("account_public_access_block")]
    held = {k for b in blocks if isinstance(b, Mapping) for k, v in b.items() if v is True}
    listed = data.get("acl_allows_public")
    by_list = None if not isinstance(listed, list) else bool(listed)
    by_policy = _lets(data.get("public_statements"))
    if "RestrictPublicBuckets" in held:
        by_policy = False
    if "IgnorePublicAcls" in held:
        by_list = False
    if True in (by_list, by_policy):
        what = "its policy" if by_policy else "its access list"
        return _door(True, f"{what} lets everyone in", "")
    if None in (by_list, by_policy):
        note = _UNREAD if by_policy is None else "whom its access list lets in was not read"
        return LiveDoor(name="setting", address=None, address_note=note)
    stops = held & {"RestrictPublicBuckets", "IgnorePublicAcls"}
    tail = ", because its public access is blocked" if stops else ""
    return _door(False, "", f"neither its policy nor its access list lets anyone in{tail}")


def _function(data: Mapping[str, Any]) -> list[LiveDoor]:
    """Return the two ways in to a function: its web address, and a call with any AWS account."""
    said = data.get("public_statements")
    out = [
        _door(
            _lets(said, "lambda:invokefunction", {_BY_URL: "false"}),
            "its policy lets everyone call it",
            "its policy lets nobody outside call it",
        )
    ]
    if data.get("function_url_auth") == "NONE":
        out.append(
            _door(
                _lets(said, "lambda:invokefunctionurl", {_URL: "NONE", _BY_URL: "true"}),
                "anyone may call it at its web address",
                "it has a web address, and its policy lets nobody outside call it there",
            )
        )
    return out


def _api(data: Mapping[str, Any], named: Iterable[Asset]) -> LiveDoor:
    kinds = strings(data.get("endpoint_types"))
    if "PRIVATE" in kinds:
        return _door(False, "", "it is private", "443")
    open_ = "it has a public address"
    if data.get("execute_endpoint_disabled") is True:
        plain = [n.name for n in named if n.metadata.get("mutual_tls") is False]
        if not plain:
            note = (
                "its own address is switched off, and no name that needs no client certificate "
                "was found"
            )
            return LiveDoor(name="setting", address=None, address_note=note, listens="443")
        open_ = f"it answers at {plain[0]}"[:200]
    if data.get("has_policy") is not True:
        return _door(True, open_, "", "443")
    lets = _lets(data.get("public_statements"))
    yes = f"{open_}, and its policy lets everyone in"
    return _door(lets, yes, "its policy lets nobody outside in", "443")


def _control_plane(data: Mapping[str, Any]) -> list[LiveDoor] | None:
    """Return the way in to a cluster's control plane, with the ranges that it lets in."""
    is_on, ranges = data.get("endpoint_public_access"), data.get("public_access_cidrs")
    if not isinstance(is_on, bool) or not isinstance(ranges, list):
        return None
    named = strings(ranges) or ["0.0.0.0/0"]
    return [
        LiveDoor(
            address=is_on,
            address_note=f"its control plane has {'a' if is_on else 'no'} public address",
            walls=[
                LiveWall(
                    name="firewall",
                    what="the list of its control plane",
                    rules=[LiveNetworkRule(allow=True, source=r) for r in named],
                )
            ],
            listens="443",
        )
    ]
